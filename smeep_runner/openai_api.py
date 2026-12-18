"""OpenAI-compatible backend (--api openai): /v1/chat/completions.

For servers that speak the OpenAI API rather than Ollama's: vLLM, llama.cpp's
llama-server, LM Studio, a proxy in front of any of them, or Ollama's own /v1.

The API reports less than Ollama's does, so a result says less:
- No load time or memory: the server loads models on its own terms.
- No build details (quantization, digest): pass --quantization to record it.
- Speed is timed by SMEEP from the stream, not by the server: prompt speed
  from the time to the first token, generation speed from the tokens after
  it. Network and queueing count, so on a busy or distant server it reads low.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .backends import TurnError, request_error, tool_loop

# A key for servers that want one. Only this variable is read: an
# OPENAI_API_KEY meant for OpenAI shouldn't be sent to whatever --host is.
API_KEY_ENV = "SMEEP_API_KEY"


def base_url(host: str) -> str:
    """The API root, ending in /v1: http://box:8000 and http://box:8000/v1 both work."""
    host = host if "//" in host else f"http://{host}"
    host = host.rstrip("/")
    return host if urlsplit(host).path else f"{host}/v1"


def _request(base: str, path: str, body: dict | None = None) -> urllib.request.Request:
    headers = {"Content-Type": "application/json"}
    key = os.environ.get(API_KEY_ENV)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    return urllib.request.Request(f"{base}{path}", data=data, headers=headers)


def models(host: str) -> tuple[list[str] | None, str]:
    """Model ids the server lists, or (None, error)."""
    try:
        with urllib.request.urlopen(_request(base_url(host), "/models"), timeout=10) as r:
            data = json.loads(r.read())
        return [m.get("id", "") for m in data.get("data") or []], ""
    except Exception as e:
        return None, request_error(e)


def _sampling(options: dict | None) -> dict:
    """Ollama-style plan options in OpenAI's names. num_ctx has no equivalent:
    the context window is the server's setting."""
    o = options or {}
    out = {k: o[k] for k in ("temperature", "seed", "top_p") if k in o}
    if "num_predict" in o:
        out["max_tokens"] = o["num_predict"]
    return out


def _response_format(fmt) -> dict:
    if fmt == "json":
        return {"type": "json_object"}
    return {"type": "json_schema", "json_schema": {"name": "answer", "schema": fmt}}


def warm_up(host: str, model: str, timeout: int) -> tuple[bool, float, str | None]:
    """A one-token request, so the first test doesn't pay for loading the model."""
    body = {"model": model, "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1, "stream": False}
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(_request(base_url(host), "/chat/completions", body),
                                    timeout=timeout) as r:
            r.read()
        return True, time.monotonic() - t0, None
    except Exception as e:
        return False, time.monotonic() - t0, request_error(e)


def run_infer(host: str, model: str, prompt: str, timeout: int,
              options: dict | None = None, fmt=None):
    """One prompt, streamed so SMEEP can time it. Same return shape as
    backends.run_infer: (reply, None, ms, err, metrics)."""
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "stream": True, "stream_options": {"include_usage": True}, **_sampling(options)}
    if fmt is not None:
        body["response_format"] = _response_format(fmt)

    t0 = time.monotonic()
    first = None
    parts: list[str] = []
    usage = None
    finish = None

    def ms() -> int:
        return int((time.monotonic() - t0) * 1000)

    try:
        with urllib.request.urlopen(_request(base_url(host), "/chat/completions", body),
                                    timeout=timeout) as r:
            if "text/event-stream" not in (r.headers.get("Content-Type") or ""):
                # Not streamed after all: one reply, and no timing to take from it.
                data = json.loads(r.read())
                choice = (data.get("choices") or [{}])[0]
                text = (choice.get("message") or {}).get("content") or ""
                if choice.get("finish_reason") == "length" and not text:
                    return "", None, ms(), "LENGTH", None
                return text, None, ms(), None, _metrics(data.get("usage"), None, None, None)
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                chunk = json.loads(payload)
                if chunk.get("error"):
                    err = chunk["error"]
                    raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    text = delta.get("content") or ""
                    # Reasoning models stream their thinking first; it is
                    # generated tokens all the same.
                    thinking = delta.get("reasoning_content") or delta.get("reasoning")
                    if first is None and (text or thinking):
                        first = time.monotonic()
                    parts.append(text)
                    finish = choice.get("finish_reason") or finish
                if chunk.get("usage"):
                    usage = chunk["usage"]
                if time.monotonic() - t0 > timeout:
                    return None, None, ms(), "TIMEOUT", None
    except Exception as e:
        return None, None, ms(), request_error(e), None

    end = time.monotonic()
    text = "".join(parts)
    metrics = _metrics(usage, t0, first, end)
    if finish == "length" and not text:
        return "", None, ms(), "LENGTH", metrics
    return text, None, ms(), None, metrics


def _metrics(usage: dict | None, t0, first, end) -> dict | None:
    """Token counts from the server's usage block; rates timed by SMEEP.

    Prompt speed: prompt tokens over the time to the first token. Generation
    speed: the tokens after the first over the time after it."""
    if not usage:
        return None
    out: dict = {}
    pt, gt = usage.get("prompt_tokens"), usage.get("completion_tokens")
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    if isinstance(pt, int):
        processed = max(pt - cached, 0)
        out["prompt_tokens"] = processed
        if cached:
            out["prompt_cached_tokens"] = cached
        if processed and first and first > t0:
            out["prompt_per_s"] = round(processed / (first - t0), 1)
    if isinstance(gt, int):
        out["gen_tokens"] = gt
        if gt > 1 and first and end > first:
            out["gen_per_s"] = round((gt - 1) / (end - first), 1)
    return out or None


def run_tools(host: str, model: str, prompt: str, sandbox, tool_names,
              timeout: int, max_turns: int = 8, options: dict | None = None,
              system: str | None = None):
    """A tool-calling conversation through /v1/chat/completions (see backends.tool_loop)."""
    base = base_url(host)

    def send(messages, offered, remaining):
        body = {"model": model, "messages": messages, "tools": offered, "stream": False,
                **_sampling(options)}
        try:
            with urllib.request.urlopen(_request(base, "/chat/completions", body),
                                        timeout=max(1, remaining)) as r:
                data = json.loads(r.read())
        except Exception as e:
            raise TurnError(request_error(e)) from e
        choice = (data.get("choices") or [{}])[0]
        msg = dict(choice.get("message") or {})
        msg.setdefault("role", "assistant")
        return msg, choice.get("finish_reason")

    def result(call, name, content):
        return {"role": "tool", "tool_call_id": call.get("id") or "", "content": content}

    return tool_loop(send, result, prompt, sandbox, tool_names, timeout, max_turns, system)
