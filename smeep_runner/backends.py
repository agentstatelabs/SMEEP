"""Execution backends: ollama (mode=infer) and openclaw (mode=agent).

Each backend exposes a single `run` function that takes (model, prompt, timeout)
and returns (reply_text, tool_calls_or_None, duration_ms, error_or_None).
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


def ollama_preload(host: str, model: str, timeout: int = 300) -> tuple[bool, float]:
    """Warm a model into memory. Returns (loaded, elapsed_seconds)."""
    root = _ollama_root(host)
    payload = json.dumps(
        {"model": model, "prompt": "hi", "stream": False, "options": {"num_predict": 5}}
    ).encode()
    req = urllib.request.Request(
        f"{root}/api/generate", data=payload,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return True, time.monotonic() - t0
    except Exception:
        return False, time.monotonic() - t0


def run_infer(host: str, model: str, prompt: str, timeout: int):
    """Call Ollama /api/generate. Returns (reply, None, ms, err)."""
    root = _ollama_root(host)
    payload = json.dumps(
        {"model": model, "prompt": prompt, "stream": False}
    ).encode()
    req = urllib.request.Request(
        f"{root}/api/generate", data=payload,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
        ms = int((time.monotonic() - t0) * 1000)
        return data.get("response", ""), None, ms, None
    except urllib.error.URLError as e:
        ms = int((time.monotonic() - t0) * 1000)
        return None, None, ms, "TIMEOUT" if "timed out" in str(e).lower() else str(e)
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return None, None, ms, str(e)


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
