"""Execution backends: ollama (mode=infer, mode=tools) and openclaw (mode=agent).

Each backend returns (reply_text, tool_calls_or_None, duration_ms, error_or_None);
run_tools also returns the trace of calls the model made.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid


# ── Ollama (mode=infer) ───────────────────────────────────────────────────────


def _ollama_root(host: str) -> str:
    return host.split("/v1")[0].rstrip("/")


def _http_error(e: urllib.error.HTTPError) -> str:
    """Ollama explains a refused request in the body, e.g.
    {"error": "registry.ollama.ai/library/x does not support tools"}:
    report that, not just "HTTP Error 400: Bad Request"."""
    try:
        body = e.read().decode("utf-8", "replace")
    except Exception:
        body = ""
    try:
        detail = json.loads(body).get("error") or body
    except (json.JSONDecodeError, AttributeError):
        detail = body
    return f"HTTP {e.code}: {(detail or e.reason or '').strip()[:300]}"


def _reply(body: bytes) -> dict:
    """Parse a reply from /api/generate or /api/chat.

    SMEEP asks for one JSON object ("stream": false), but some servers stream
    anyway: one JSON object per line, each with a piece of the text, and the
    counters on the last. Put those back together into the single reply
    Ollama would have sent."""
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        chunks = [json.loads(line) for line in body.splitlines() if line.strip()]
        if len(chunks) < 2:
            raise
    for c in chunks:
        if c.get("error"):
            raise RuntimeError(c["error"])
    data = dict(chunks[-1])
    if any("response" in c for c in chunks):
        data["response"] = "".join(c.get("response") or "" for c in chunks)
    if any("message" in c for c in chunks):
        msgs = [c.get("message") or {} for c in chunks]
        msg = {"role": next((m["role"] for m in msgs if m.get("role")), "assistant"),
               "content": "".join(m.get("content") or "" for m in msgs)}
        thinking = "".join(m.get("thinking") or "" for m in msgs)
        if thinking:
            msg["thinking"] = thinking
        calls = [tc for m in msgs for tc in (m.get("tool_calls") or [])]
        if calls:
            msg["tool_calls"] = calls
        data["message"] = msg
    return data


def ollama_ping(host: str) -> tuple[bool, str]:
    """Verify Ollama is reachable and return (ok, message)."""
    url = f"{_ollama_root(host)}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read())
            n = len(data.get("models", []))
            return True, f"{n} models available"
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        return False, str(e)


def ollama_version(host: str) -> str:
    url = f"{_ollama_root(host)}/api/version"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return json.loads(r.read()).get("version", "")
    except Exception:
        return ""


# Keep the model loaded for the whole run, whatever the server's default
# (a Jetson set to OLLAMA_KEEP_ALIVE=0 would otherwise reload it for every
# request and every test's time would include the load). The run unloads the
# model when it finishes.
KEEP_ALIVE = "10m"


def ollama_model_info(host: str, model: str) -> dict:
    """What the tag actually resolved to on this server: on Apple silicon the
    same tag can be an MLX build, elsewhere GGUF. Empty fields are left out."""
    root = _ollama_root(host)
    info: dict = {}
    try:
        req = urllib.request.Request(
            f"{root}/api/show", data=json.dumps({"model": model}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read()).get("details") or {}
        info = {
            "quantization": d.get("quantization_level"),
            "parameter_count": d.get("parameter_size"),
            "format": d.get("format"),
            "runner": d.get("runner"),  # only when the server says; GGUF has two engines
        }
        with urllib.request.urlopen(f"{root}/api/tags", timeout=10) as r:
            for m in json.loads(r.read()).get("models", []):
                if model in (m.get("name"), m.get("model")):
                    info["digest"] = (m.get("digest") or "")[:12]
    except Exception:
        pass
    return {k: v for k, v in info.items() if isinstance(v, str) and v}


def ollama_unload(host: str, model: str) -> None:
    root = _ollama_root(host)
    req = urllib.request.Request(
        f"{root}/api/generate",
        data=json.dumps({"model": model, "keep_alive": 0}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except Exception:
        pass


def ollama_preload(host: str, model: str, timeout: int = 300,
                   num_ctx: int | None = None) -> tuple[bool, float, str | None]:
    """Warm a model into memory. Returns (loaded, elapsed_seconds, error)."""
    root = _ollama_root(host)
    # Load with the run's num_ctx: a different one makes Ollama reload the
    # model on the first test, and that test's time would include the load.
    opts: dict = {"num_predict": 5, **({"num_ctx": num_ctx} if num_ctx else {})}
    payload = json.dumps(
        {"model": model, "prompt": "hi", "stream": False, "keep_alive": KEEP_ALIVE,
         "options": opts}
    ).encode()
    req = urllib.request.Request(
        f"{root}/api/generate", data=payload,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return True, time.monotonic() - t0, None
    except urllib.error.HTTPError as e:
        return False, time.monotonic() - t0, _http_error(e)
    except Exception as e:
        return False, time.monotonic() - t0, str(e)


def run_infer(host: str, model: str, prompt: str, timeout: int,
              options: dict | None = None, fmt=None):
    """Call Ollama /api/generate. Returns (reply, None, ms, err, metrics).

    `fmt` is Ollama's `format`: "json" or a JSON schema the reply must match.
    `metrics` is Ollama's own timing for the request (see _metrics), or None.
    """
    root = _ollama_root(host)
    body = {"model": model, "prompt": prompt, "stream": False, "keep_alive": KEEP_ALIVE}
    if options:
        body["options"] = options
    if fmt is not None:
        body["format"] = fmt
    payload = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{root}/api/generate", data=payload,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = _reply(r.read())
        ms = int((time.monotonic() - t0) * 1000)
        if data.get("done_reason") == "length" and not data.get("response"):
            return "", None, ms, "LENGTH", _metrics(data)
        return data.get("response", ""), None, ms, None, _metrics(data)
    except urllib.error.HTTPError as e:
        ms = int((time.monotonic() - t0) * 1000)
        return None, None, ms, _http_error(e), None
    except urllib.error.URLError as e:
        ms = int((time.monotonic() - t0) * 1000)
        return None, None, ms, "TIMEOUT" if "timed out" in str(e).lower() else str(e), None
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return None, None, ms, str(e), None


def _metrics(data: dict) -> dict | None:
    """Speed from Ollama's own counters, which exclude network and queueing.

    Ollama counts prompt tokens served from its prompt cache in
    prompt_eval_count but not in prompt_eval_duration, so the prompt rate
    only uses the tokens it actually processed."""
    out: dict = {}
    pc, pd = data.get("prompt_eval_count"), data.get("prompt_eval_duration")
    cached = data.get("prompt_eval_cached_count") or 0
    if isinstance(pc, int):
        processed = max(pc - cached, 0)
        out["prompt_tokens"] = processed
        if cached:
            out["prompt_cached_tokens"] = cached
        if processed and pd:
            out["prompt_per_s"] = round(processed / (pd / 1e9), 1)
    ec, ed = data.get("eval_count"), data.get("eval_duration")
    if isinstance(ec, int) and ed:
        out["gen_tokens"] = ec
        out["gen_per_s"] = round(ec / (ed / 1e9), 1)
    return out or None


def ollama_resources(host: str, model: str, attempts: int = 3) -> dict:
    """Memory the loaded model takes, from /api/ps: total and the part on the
    GPU (all of it on Apple silicon; on a Jetson, what didn't spill to CPU).

    Some llama.cpp builds leave memory-mapped weights out of /api/ps, which
    then reports a few hundred MB for a multi-GB model. A figure under half
    the model's file size is left out rather than recorded as fact.
    """
    root = _ollama_root(host)
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(f"{root}/api/ps", timeout=10) as r:
                loaded = json.loads(r.read()).get("models", [])
        except Exception:
            loaded = []
        for m in loaded:
            if model in (m.get("name"), m.get("model")):
                out = {
                    "memory_mb": round((m.get("size") or 0) / 2**20),
                    "gpu_memory_mb": round((m.get("size_vram") or 0) / 2**20),
                    "context_length": m.get("context_length"),
                }
                file_mb = _model_file_mb(root, model)
                if file_mb and out["memory_mb"] < file_mb / 2:
                    del out["memory_mb"], out["gpu_memory_mb"]
                return {k: v for k, v in out.items() if isinstance(v, int) and v > 0}
        if attempt + 1 < attempts:
            time.sleep(2)
    return {}


def _model_file_mb(root: str, model: str) -> int | None:
    try:
        with urllib.request.urlopen(f"{root}/api/tags", timeout=10) as r:
            for m in json.loads(r.read()).get("models", []):
                if model in (m.get("name"), m.get("model")) and m.get("size"):
                    return round(m["size"] / 2**20)
    except Exception:
        pass
    return None


# ── Ollama with tools (mode=tools) ───────────────────────────────────────────
#
# SMEEP runs the agent loop itself: offer the model tools, execute whatever it
# calls in the test's sandbox, hand back the results, and repeat until it
# answers without calling anything. Owning the loop is what makes tool-calling
# tests runnable with nothing but Ollama, and what lets the result record
# exactly which tools were called with which arguments.

MAX_TRACE_ARG = 120


def _trace_args(args) -> dict:
    if not isinstance(args, dict):
        return {"_raw": str(args)[:MAX_TRACE_ARG]}
    out = {}
    for k, v in args.items():
        v = v if isinstance(v, str) else json.dumps(v)
        out[str(k)] = v if len(v) <= MAX_TRACE_ARG else v[:MAX_TRACE_ARG] + "…"
    return out


def run_tools(host: str, model: str, prompt: str, sandbox, tool_names,
              timeout: int, max_turns: int = 8, options: dict | None = None,
              system: str | None = None):
    """Drive a tool-calling conversation through Ollama /api/chat.

    Returns (reply, tool_call_count, ms, err, trace). `err` is None when the
    model finished on its own. A model that keeps calling tools past
    `max_turns` gets err "MAX_TURNS", which the runner scores as a FAIL rather
    than an infrastructure error: never finishing is the model's failure.
    """
    from . import tools as toolkit

    root = _ollama_root(host)
    offered = toolkit.definitions(tool_names)
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    trace: list[dict] = []
    calls = 0
    reply = ""
    t0 = time.monotonic()
    deadline = t0 + timeout

    def elapsed_ms() -> int:
        return int((time.monotonic() - t0) * 1000)

    for _ in range(max_turns):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, calls, elapsed_ms(), "TIMEOUT", trace
        body = {"model": model, "messages": messages, "tools": offered, "stream": False,
                "keep_alive": KEEP_ALIVE}
        if options:
            body["options"] = options
        req = urllib.request.Request(
            f"{root}/api/chat", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=max(1, remaining)) as r:
                data = _reply(r.read())
        except urllib.error.HTTPError as e:
            return None, calls, elapsed_ms(), _http_error(e), trace
        except urllib.error.URLError as e:
            err = "TIMEOUT" if "timed out" in str(e).lower() else str(e)
            return None, calls, elapsed_ms(), err, trace
        except TimeoutError:
            return None, calls, elapsed_ms(), "TIMEOUT", trace
        except Exception as e:
            return None, calls, elapsed_ms(), str(e), trace

        msg = data.get("message") or {}
        messages.append(msg)
        reply = msg.get("content") or ""
        requested = msg.get("tool_calls") or []
        if not requested:
            # Cut off by the context window (num_ctx), usually mid-thought:
            # say so rather than record an unexplained empty reply.
            if data.get("done_reason") == "length":
                return reply, calls, elapsed_ms(), "LENGTH", trace
            return reply, calls, elapsed_ms(), None, trace

        for call in requested:
            calls += 1
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args = None
            entry = {"name": name, "args": _trace_args(args if args is not None else fn.get("arguments"))}
            try:
                if args is None:
                    raise toolkit.ToolError("arguments are not valid JSON")
                content = sandbox.call(name, args if args else {})
                entry["ok"] = True
            except toolkit.ToolError as e:
                content = f"error: {e}"
                entry["ok"] = False
                entry["error"] = str(e)[:200]
            trace.append(entry)
            messages.append({"role": "tool", "content": content, "tool_name": name})

    return reply, calls, elapsed_ms(), "MAX_TURNS", trace


# ── OpenClaw (mode=agent) ─────────────────────────────────────────────────────


def openclaw_available() -> bool:
    return shutil.which("openclaw") is not None


def run_agent(model: str, prompt: str, timeout: int):
    """Shell out to `openclaw agent`. Returns (reply, tool_calls, ms, err)."""
    if not openclaw_available():
        return None, None, 0, "openclaw CLI not found (mode=agent requires OpenClaw backend)"

    session_id = str(uuid.uuid4())
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            [
                "openclaw", "agent",
                "--agent", "main",
                "--model", f"local/{model}",
                "--session-id", session_id,
                "--json",
                "--timeout", str(timeout),
                "--message", prompt,
            ],
            capture_output=True, text=True, timeout=timeout + 30,
        )
        ms = int((time.monotonic() - t0) * 1000)
        if r.returncode != 0:
            return None, None, ms, f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}"
        data = json.loads(r.stdout)
        if data.get("status") != "ok":
            if data.get("status") == "timeout":
                return None, None, ms, "TIMEOUT"
            return None, None, ms, f"status={data.get('status')}"
        result = data.get("result", {})
        text = (result.get("payloads") or [{}])[0].get("text", "")
        meta = result.get("meta", {})
        tool_calls = meta.get("toolSummary", {}).get("calls", 0)
        ms = meta.get("durationMs", ms)
        return text, tool_calls, ms, None
    except subprocess.TimeoutExpired:
        return None, None, timeout * 1000, "TIMEOUT"
    except json.JSONDecodeError as e:
        return None, None, int((time.monotonic() - t0) * 1000), f"JSON error: {e}"
    except Exception as e:
        return None, None, int((time.monotonic() - t0) * 1000), str(e)
