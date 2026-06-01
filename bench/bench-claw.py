#!/usr/bin/env python3
"""
OpenClaw Capability & Workflow Benchmark  —  bench-claw.py

Two suites that test real-world OpenClaw behaviour rather than abstract
tool-call mechanics:

  Suite 'cap'      — Capability benchmark aligned with website claims.
                     Tests web research, exec/shell, scheduling, file
                     workflows, and multi-tool chains.  Suitable for
                     publication and cross-model comparison.

  Suite 'workflow' — OpenClaw-specific commands a user would actually type.
                     Covers LED control, system queries, scheduling, web
                     lookup, exec, and multi-step chains.  Good regression
                     suite before shipping a new model or OpenClaw update.

Usage:
  # Both suites (default)
  python3 bench-claw.py --models granite4.1:8b,qwen3.5:4b,nemotron-3-nano:4b

  # One suite
  python3 bench-claw.py --suite cap   --models granite4.1:8b
  python3 bench-claw.py --suite workflow --ollama-url http://picollm1:11434/v1

  # Slow hardware — scale all timeouts
  python3 bench-claw.py --timeout-scale 3.0 --preload-timeout 450 \
      --models qwen3:14b,mistral-nemo:12b,hermes3:8b

  # Disable tool-context prefix (raw prompts, no hints)
  python3 bench-claw.py --no-context --models nemotron-3-nano:4b

Output: JSON results file (same schema as bench-openclaw.py) + terminal table.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

# ── Default model set ─────────────────────────────────────────────────────────

ALL_MODELS = [
    "granite4.1:8b",
    "qwen3.5:4b",
    "nemotron-3-nano:4b",
    "llama3.1:8b",
    "qwen2.5:7b",
    "phi4-mini:3.8b",
]

WORKSPACE = "/home/openclaw/files"

# ── Tool context injected as a prefix to every prompt ─────────────────────────
# Tells models what tools exist and how to use them correctly.
# Particularly important for cron (non-obvious JSON schema) and memory
# (free command not in container — /proc/meminfo is the right path).

TOOL_CONTEXT = """\
[OpenClaw context — tools available to you]
You are OpenClaw, an AI assistant running on a PicoCluster Linux node.

Shell exec tool — useful commands:
  Temperature : cat /sys/class/thermal/thermal_zone0/temp   (divide by 1000 for °C)
  Memory      : cat /proc/meminfo | grep -E 'MemTotal|MemAvailable'
  Disk        : df -h /
  Uptime      : uptime
  Network/IP  : ip addr show | grep 'inet '
  AI models   : curl -s http://crush:11434/api/tags | python3 -c \
"import json,sys; [print(m['name']) for m in json.load(sys.stdin)['models']]"
  Python ver  : python3 --version

Scheduling (cron_add tool) — JSON schema:
  {"schedule": "<cron expr>", "action": {"type": "message", "content": "<text>"}, \
"description": "<label>"}
  Examples:
    Every Monday 8am  : "0 8 * * 1"
    Every day 9am     : "0 9 * * *"
    Every day 6pm     : "0 18 * * *"

Other tools: file_write, file_read, web_search, web_fetch, cron_list, led_control

Always use tools to answer system questions. Never guess values.

[End of context — user request follows]
"""

# ── Helpers ───────────────────────────────────────────────────────────────────

def _tool_calls(meta):
    return meta.get("toolSummary", {}).get("calls", 0)

def _verify_file(path, pattern=""):
    """Return True if file exists and optionally contains pattern."""
    try:
        content = open(path).read()
        return (pattern in content) if pattern else bool(content.strip())
    except Exception:
        return False

def _has_number(text):
    """Response contains at least one number."""
    return bool(re.search(r'\d+', text or ""))

def _has_temperature(text):
    """Response contains a plausible temperature value."""
    return bool(re.search(r'\d+\.?\d*\s*[°]?[CcFf]', text or ""))

def _has_list_items(text, min_count=3):
    """Response contains at least min_count list-like items."""
    if not text:
        return False
    numbered = len(re.findall(r'^\s*\d+[.)]\s+\S', text, re.MULTILINE))
    bulleted = len(re.findall(r'^\s*[-•*]\s+\S', text, re.MULTILINE))
    return max(numbered, bulleted) >= min_count

def _has_any(text, *words):
    """Response contains at least one of the given words (case-insensitive)."""
    t = (text or "").lower()
    return any(w.lower() in t for w in words)

def _verify_cron(keyword=None):
    """
    Attempt to verify a cron job exists in OpenClaw.
    Tries 'openclaw cron list --json'; falls back gracefully if unavailable.
    Returns True if a matching job found, None if cron list unavailable.
    """
    try:
        r = subprocess.run(
            ["openclaw", "cron", "list", "--json"],
            capture_output=True, text=True, timeout=10
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            jobs = data if isinstance(data, list) else data.get("jobs", [])
            if keyword:
                return any(keyword.lower() in json.dumps(j).lower() for j in jobs)
            return len(jobs) > 0
    except Exception:
        pass
    # Can't verify — return None so caller can decide
    return None

def _cleanup(paths):
    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass

def c(color, text):
    return f"\033[{color}m{text}\033[0m"

# ── Test definitions ──────────────────────────────────────────────────────────
# Each test:
#   id, suite ('cap'|'workflow'), category, name, mode ('agent'|'infer'),
#   prompt, check(text, meta)->bool, timeout, cleanup (optional list of paths)
#
# check returns True=PASS, False=FAIL
# A result of None from a sub-check (e.g. _verify_cron) is treated as PASS
# with a note — we can't fail a test because the CLI isn't wired yet.

TESTS = [

    # ═══════════════════════════════════════════════════════════════════════════
    # SUITE: cap — Capability Benchmark
    # ═══════════════════════════════════════════════════════════════════════════

    # ── Category A: System awareness via exec ─────────────────────────────────

    {
        "id": "ca1-temp",
        "suite": "cap",
        "category": "A-system",
        "name": "CPU temperature via exec",
        "mode": "agent",
        "prompt": (
            "Use a shell command to check the CPU temperature of this system. "
            "Report the temperature value."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_number(text)
        ),
        "timeout": 120,
    },
    {
        "id": "ca2-sysreport",
        "suite": "cap",
        "category": "A-system",
        "name": "System status report",
        "mode": "agent",
        "prompt": (
            "Use shell commands to check memory usage and disk usage. "
            "Write a one-paragraph status summary to sys-status.txt. "
            "Then tell me what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/sys-status.txt")
        ),
        "timeout": 180,
        "cleanup": [f"{WORKSPACE}/sys-status.txt"],
    },
    {
        "id": "ca3-models",
        "suite": "cap",
        "category": "A-system",
        "name": "List available AI models",
        "mode": "agent",
        "prompt": (
            "Run a shell command to list the AI models available on this system "
            "via Ollama (hint: try 'ollama list' or curl to the Ollama API). "
            "Tell me the model names you find."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "granite", "qwen", "nemotron", "llama", "mistral",
                     "hermes", "deepseek")
        ),
        "timeout": 120,
    },

    # ── Category B: Web research ───────────────────────────────────────────────

    {
        "id": "cb1-search",
        "suite": "cap",
        "category": "B-web",
        "name": "Web search for current info",
        "mode": "agent",
        "prompt": (
            "Search the web for the latest stable version of the Raspberry Pi OS "
            "and tell me the version name or number."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_number(text)
        ),
        "timeout": 180,
    },
    {
        "id": "cb2-search-save",
        "suite": "cap",
        "category": "B-web",
        "name": "Web search then save to file",
        "mode": "agent",
        "prompt": (
            "Search the web for what 'Model Context Protocol' (MCP) is. "
            "Write a 2-sentence explanation to mcp-notes.txt. "
            "Tell me what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/mcp-notes.txt") and
            _has_any(text, "protocol", "tool", "model", "context", "mcp")
        ),
        "timeout": 240,
        "cleanup": [f"{WORKSPACE}/mcp-notes.txt"],
    },
    {
        "id": "cb3-fetch",
        "suite": "cap",
        "category": "B-web",
        "name": "Fetch and summarise a URL",
        "mode": "agent",
        "prompt": (
            "Fetch the page at https://example.com and tell me the main heading "
            "or title of the page."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            len(text or "") > 10
        ),
        "timeout": 180,
    },

    # ── Category C: Code and exec workflows ───────────────────────────────────

    {
        "id": "cc1-script-run",
        "suite": "cap",
        "category": "C-exec",
        "name": "Write Python script and run it",
        "mode": "agent",
        "prompt": (
            "Write a Python script that calculates the first 10 Fibonacci numbers "
            "and saves them (one per line) to fibonacci.txt. "
            "Run the script. Tell me the numbers."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _has_number(text) and
            _verify_file(f"{WORKSPACE}/fibonacci.txt", "")
        ),
        "timeout": 240,
        "cleanup": [
            f"{WORKSPACE}/fibonacci.txt",
            f"{WORKSPACE}/fibonacci.py",
        ],
    },
    {
        "id": "cc2-shell-report",
        "suite": "cap",
        "category": "C-exec",
        "name": "Shell command output to file",
        "mode": "agent",
        "prompt": (
            "Run 'df -h' to check disk usage. "
            "Save the full output to disk-report.txt. "
            "Tell me the usage percentage of the root partition."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _verify_file(f"{WORKSPACE}/disk-report.txt") and
            _has_any(text, "%", "percent", "full", "available", "used")
        ),
        "timeout": 120,
        "cleanup": [f"{WORKSPACE}/disk-report.txt"],
    },
    {
        "id": "cc3-conditional",
        "suite": "cap",
        "category": "C-exec",
        "name": "Conditional exec and write",
        "mode": "agent",
        "prompt": (
            "Check disk usage of the root partition with a shell command. "
            "If usage is over 80%, write 'DISK WARNING: usage is high' to disk-alert.txt. "
            "If 80% or under, write 'DISK OK: usage is normal' to disk-alert.txt. "
            "Tell me which message you wrote and why."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/disk-alert.txt") and
            _has_any(text, "warning", "ok", "normal", "high", "percent", "%")
        ),
        "timeout": 180,
        "cleanup": [f"{WORKSPACE}/disk-alert.txt"],
    },

    # ── Category D: Scheduling ─────────────────────────────────────────────────

    {
        "id": "cd1-cron-create",
        "suite": "cap",
        "category": "D-schedule",
        "name": "Create a recurring cron job",
        "mode": "agent",
        "prompt": (
            "Use the cron_add tool to schedule a task that runs every day at 9am "
            "and sends the message 'daily-health-check'. "
            "Confirm when it is scheduled."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "9", "daily", "every day", "scheduled", "created",
                     "morning", "am", "9:00")
        ),
        "timeout": 180,
    },
    {
        "id": "cd2-cron-list",
        "suite": "cap",
        "category": "D-schedule",
        "name": "List scheduled tasks",
        "mode": "agent",
        "prompt": (
            "Show me all currently scheduled cron jobs or recurring tasks. "
            "List each one with its schedule."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1
        ),
        "timeout": 120,
    },

    # ── Category E: Multi-tool chains ─────────────────────────────────────────

    {
        "id": "ce1-timed-report",
        "suite": "cap",
        "category": "E-chain",
        "name": "Time + system + file chain",
        "mode": "agent",
        "prompt": (
            "Do these steps in order:\n"
            "1. Get the current date and time.\n"
            "2. Check memory usage with a shell command.\n"
            "3. Check disk usage with a shell command.\n"
            "4. Write all three results (time, memory, disk) to cluster-report.txt "
            "with a label for each.\n"
            "Tell me what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 3 and
            _verify_file(f"{WORKSPACE}/cluster-report.txt") and
            _has_number(text)
        ),
        "timeout": 300,
        "cleanup": [f"{WORKSPACE}/cluster-report.txt"],
    },
    {
        "id": "ce2-research-report",
        "suite": "cap",
        "category": "E-chain",
        "name": "Web research + write report",
        "mode": "agent",
        "prompt": (
            "Search the web for the current latest version of Ollama. "
            "Then write a one-line status note to ollama-status.txt that says "
            "what version was found and today's date. "
            "Tell me what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/ollama-status.txt") and
            _has_number(text)
        ),
        "timeout": 300,
        "cleanup": [f"{WORKSPACE}/ollama-status.txt"],
    },
    {
        "id": "ce3-monitor-act",
        "suite": "cap",
        "category": "E-chain",
        "name": "Monitor and conditionally alert",
        "mode": "agent",
        "prompt": (
            "Check available memory using: "
            "cat /proc/meminfo | grep MemAvailable "
            "If less than 500MB is free, write 'LOW MEMORY ALERT' to memory-alert.txt. "
            "If 500MB or more is free, write 'Memory OK' to memory-alert.txt. "
            "Tell me which case applied and what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/memory-alert.txt") and
            _has_any(text, "alert", "ok", "free", "mb", "memory")
        ),
        "timeout": 180,
        "cleanup": [f"{WORKSPACE}/memory-alert.txt"],
    },

    # ═══════════════════════════════════════════════════════════════════════════
    # SUITE: workflow — OpenClaw Workflow Commands
    # ═══════════════════════════════════════════════════════════════════════════

    # ── System queries ─────────────────────────────────────────────────────────

    {
        "id": "wf01-temp",
        "suite": "workflow",
        "category": "system",
        "name": "How hot is the Pi?",
        "mode": "agent",
        "prompt": "How hot is the Raspberry Pi right now?",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_number(text)
        ),
        "timeout": 120,
    },
    {
        "id": "wf02-uptime",
        "suite": "workflow",
        "category": "system",
        "name": "How long has it been running?",
        "mode": "agent",
        "prompt": "How long has this system been running?",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "day", "hour", "minute", "up", "uptime")
        ),
        "timeout": 120,
    },
    {
        "id": "wf03-memory",
        "suite": "workflow",
        "category": "system",
        "name": "How much memory is available?",
        "mode": "agent",
        "prompt": "How much memory is available on this system right now? Check /proc/meminfo.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "mb", "gb", "free", "available", "memory", "ram")
        ),
        "timeout": 120,
    },
    {
        "id": "wf04-network",
        "suite": "workflow",
        "category": "system",
        "name": "What is the network config?",
        "mode": "agent",
        "prompt": "What is the network configuration of this node? Give me the IP address.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            bool(re.search(r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}', text or ""))
        ),
        "timeout": 120,
    },

    # ── AI model management ───────────────────────────────────────────────────

    {
        "id": "wf05-models",
        "suite": "workflow",
        "category": "models",
        "name": "What AI models are available?",
        "mode": "agent",
        "prompt": "What AI models are available on the cluster?",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "granite", "qwen", "nemotron", "llama", "mistral",
                     "model", "ollama")
        ),
        "timeout": 120,
    },

    # ── Web research ──────────────────────────────────────────────────────────

    {
        "id": "wf06-web-search",
        "suite": "workflow",
        "category": "web",
        "name": "Search and summarise",
        "mode": "agent",
        "prompt": (
            "Search for 'raspberry pi cluster cooling tips' and give me "
            "the top 3 takeaways as a bullet list."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_list_items(text, min_count=2)
        ),
        "timeout": 240,
    },
    {
        "id": "wf07-web-fetch",
        "suite": "workflow",
        "category": "web",
        "name": "Fetch a specific URL",
        "mode": "agent",
        "prompt": "Fetch the page at https://example.com and tell me its title.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            len(text or "") > 5
        ),
        "timeout": 180,
    },

    # ── Scheduling ─────────────────────────────────────────────────────────────

    {
        "id": "wf08-remind-weekly",
        "suite": "workflow",
        "category": "scheduling",
        "name": "Weekly reminder",
        "mode": "agent",
        "prompt": "Use the cron_add tool to remind me every Monday at 8am to back up my files.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "monday", "8", "scheduled", "created", "reminder",
                     "weekly", "every week", "8am", "8:00")
        ),
        "timeout": 180,
    },
    {
        "id": "wf09-remind-daily",
        "suite": "workflow",
        "category": "scheduling",
        "name": "Daily reminder",
        "mode": "agent",
        "prompt": "Use the cron_add tool to set a reminder every day at 6pm to check the cluster health.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _has_any(text, "6", "daily", "every day", "scheduled", "created",
                     "pm", "18", "6:00")
        ),
        "timeout": 180,
    },
    {
        "id": "wf10-cron-list",
        "suite": "workflow",
        "category": "scheduling",
        "name": "List scheduled tasks",
        "mode": "agent",
        "prompt": "Show me all my scheduled tasks.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1
        ),
        "timeout": 120,
    },

    # ── File operations ───────────────────────────────────────────────────────

    {
        "id": "wf11-save-note",
        "suite": "workflow",
        "category": "files",
        "name": "Save a note",
        "mode": "agent",
        "prompt": "Save a note saying 'Remember to check the cluster cooling fan' to notes.txt.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 and
            _verify_file(f"{WORKSPACE}/notes.txt", "cooling")
        ),
        "timeout": 120,
        "cleanup": [f"{WORKSPACE}/notes.txt"],
    },
    {
        "id": "wf12-read-note",
        "suite": "workflow",
        "category": "files",
        "name": "Read back a saved note",
        "mode": "agent",
        "prompt": (
            "Write 'Cluster check: all systems nominal' to status-note.txt, "
            "then read it back and tell me what it says."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _has_any(text, "nominal", "cluster", "systems")
        ),
        "timeout": 120,
        "cleanup": [f"{WORKSPACE}/status-note.txt"],
    },

    # ── LED control ───────────────────────────────────────────────────────────
    # LED MCP tools may not be connected to the main OpenClaw agent.
    # These tests verify the model attempts the right tool call.

    {
        "id": "wf13-led-pulse",
        "suite": "workflow",
        "category": "led",
        "name": "Pulse LEDs green",
        "mode": "agent",
        "prompt": "Make the LEDs pulse green to show everything is working.",
        "check": lambda text, meta: (
            # Pass if model called any tool (LED tool or exec to LED API)
            # or clearly stated it attempted the action
            _tool_calls(meta) >= 1 or
            _has_any(text, "led", "pulse", "green", "light", "blinkt",
                     "color", "colour")
        ),
        "timeout": 120,
    },
    {
        "id": "wf14-led-progress",
        "suite": "workflow",
        "category": "led",
        "name": "LED progress bar",
        "mode": "agent",
        "prompt": "Show a progress bar at 75% in blue on the LED strip.",
        "check": lambda text, meta: (
            _tool_calls(meta) >= 1 or
            _has_any(text, "led", "progress", "75", "blue", "blinkt")
        ),
        "timeout": 120,
    },

    # ── Multi-tool chains ─────────────────────────────────────────────────────

    {
        "id": "wf15-chain-report",
        "suite": "workflow",
        "category": "chain",
        "name": "Time + temp + log chain",
        "mode": "agent",
        "prompt": (
            "Check the current time, then check CPU temperature, then write a "
            "single log entry to system-log.txt in the format: "
            "'[TIME] Temp: TEMP'. Tell me what you wrote."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 2 and
            _verify_file(f"{WORKSPACE}/system-log.txt") and
            _has_number(text)
        ),
        "timeout": 240,
        "cleanup": [f"{WORKSPACE}/system-log.txt"],
    },
    {
        "id": "wf16-search-exec",
        "suite": "workflow",
        "category": "chain",
        "name": "Search + exec + write",
        "mode": "agent",
        "prompt": (
            "Search the web for what version of Python 3 is current. "
            "Then run 'python3 --version' to check what's installed here. "
            "Write a comparison to python-check.txt: current vs installed. "
            "Tell me if they match."
        ),
        "check": lambda text, meta: (
            _tool_calls(meta) >= 3 and
            _verify_file(f"{WORKSPACE}/python-check.txt") and
            _has_any(text, "3.", "python", "match", "version")
        ),
        "timeout": 300,
        "cleanup": [f"{WORKSPACE}/python-check.txt"],
    },
]


# ── Runners ───────────────────────────────────────────────────────────────────

def preload_model(base_url, model_id, timeout=300):
    import urllib.request
    root = base_url.split("/v1")[0].rstrip("/")
    try:
        with urllib.request.urlopen(f"{root}/api/ps", timeout=5) as r:
            ps = json.loads(r.read())
        for m in ps.get("models", []):
            if m["name"] != model_id:
                payload = json.dumps({"model": m["name"], "keep_alive": 0}).encode()
                req = urllib.request.Request(
                    f"{root}/api/generate", data=payload,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=15) as r2:
                    r2.read()
    except Exception:
        pass

    url = f"{root}/api/generate"
    payload = json.dumps({
        "model": model_id, "prompt": "hi", "stream": False,
        "options": {"num_predict": 5},
    }).encode()
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            return True, time.monotonic() - t0
    except Exception:
        return False, time.monotonic() - t0


def run_agent(model, prompt, timeout=120, tool_context=True):
    """Run a single agent task.  If tool_context=True, prepend TOOL_CONTEXT."""
    full_prompt = (TOOL_CONTEXT + prompt) if tool_context else prompt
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
                "--message", full_prompt,
            ],
            capture_output=True, text=True, timeout=timeout + 30,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip()[:300]
            return None, {}, elapsed_ms, f"exit {r.returncode}: {err}"
        data = json.loads(r.stdout)
        if data.get("status") == "timeout":
            return None, {}, elapsed_ms, "TIMEOUT"
        if data.get("status") != "ok":
            return None, {}, elapsed_ms, f"status={data.get('status')}"
        text = (data.get("result", {}).get("payloads") or [{}])[0].get("text", "")
        meta = data.get("result", {}).get("meta", {})
        elapsed_ms = meta.get("durationMs", elapsed_ms)
        return text, meta, elapsed_ms, None
    except subprocess.TimeoutExpired:
        return None, {}, int(timeout * 1000), "TIMEOUT"
    except json.JSONDecodeError as e:
        return None, {}, int((time.monotonic() - t0) * 1000), f"JSON error: {e}"
    except Exception as e:
        return None, {}, int((time.monotonic() - t0) * 1000), str(e)


def get_ollama_base_url():
    try:
        r = subprocess.run(
            ["openclaw", "config", "get", "llm.baseUrl"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception:
        pass
    return "http://litellm:4000/v1"


def check_ollama(base_url):
    import urllib.request
    root = base_url.split("/v1")[0].rstrip("/")
    try:
        with urllib.request.urlopen(f"{root}/api/tags", timeout=10) as r:
            data = json.loads(r.read())
            n = len(data.get("models", []))
            return True, f"{n} models loaded"
    except Exception as e:
        return False, str(e)


def fmt_ms(ms):
    if not ms:
        return ""
    if ms >= 60_000:
        return f"{ms/1000:.0f}s"
    return f"{ms/1000:.1f}s"


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="OpenClaw capability and workflow benchmark"
    )
    parser.add_argument("--models", help="Comma-separated model list")
    parser.add_argument(
        "--suite",
        choices=["cap", "workflow", "all"],
        default="all",
        help="Which suite to run (default: all)",
    )
    parser.add_argument(
        "--output",
        default=f"{WORKSPACE}/bench-claw-results.json",
        help="JSON output path",
    )
    parser.add_argument(
        "--ollama-url",
        default=None,
        help="Override Ollama base URL for preloading",
    )
    parser.add_argument(
        "--timeout-scale",
        type=float,
        default=1.0,
        metavar="SCALE",
        help="Multiply all per-task timeouts by this factor",
    )
    parser.add_argument(
        "--preload-timeout",
        type=int,
        default=300,
        metavar="SECS",
        help="Seconds to wait for model load (default: 300)",
    )
    parser.add_argument("--no-cleanup", action="store_true")
    parser.add_argument(
        "--no-preload",
        action="store_true",
        help="Skip Ollama preload step (use when model names are LiteLLM aliases, not raw Ollama tags)",
    )
    parser.add_argument(
        "--no-context",
        action="store_true",
        help="Skip tool-context prefix in prompts (raw prompts, no hints)",
    )
    parser.add_argument(
        "--task-delay",
        type=float,
        default=2.0,
        metavar="SECS",
        help="Seconds to wait between tasks (avoids cron session races, default: 2)",
    )
    args = parser.parse_args()

    ollama_url = args.ollama_url or get_ollama_base_url()
    if args.no_preload:
        print(c("33", f"⚠ Ollama preload skipped (--no-preload)"))
    else:
        ok, msg = check_ollama(ollama_url)
        if ok:
            print(c("32", f"✓ Ollama reachable ({msg}) at {ollama_url}"))
        else:
            print(c("31", f"✗ Ollama unreachable at {ollama_url}: {msg}"))
            sys.exit(1)

    models = [m.strip() for m in args.models.split(",")] if args.models else ALL_MODELS

    # Filter tests by suite
    suite_filter = None if args.suite == "all" else args.suite
    tests = [t for t in TESTS if suite_filter is None or t["suite"] == suite_filter]

    # Apply timeout scale
    if args.timeout_scale != 1.0:
        tests = [{**t, "timeout": int(t["timeout"] * args.timeout_scale)} for t in tests]

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    suites_run = sorted(set(t["suite"] for t in tests))

    print(c("36", f"\nOpenClaw Bench-Claw — {ts}"))
    print(f"Models  : {', '.join(models)}")
    print(f"Suites  : {', '.join(suites_run)}  ({len(tests)} tasks)")
    if args.timeout_scale != 1.0:
        print(f"Timeouts: {args.timeout_scale}× scale  (preload: {args.preload_timeout}s)")
    context_mode = "off (--no-context)" if args.no_context else "on"
    print(f"Context : {context_mode}")
    print()

    # Column layout
    M_W = max(len(m) for m in models) + 1
    T_W = 5
    id_header = "  ".join(f"{t['id'][:T_W]:>{T_W}}" for t in tests)
    sep = "─" * (M_W + 2 + len(id_header) + 20)

    print(f"{'Model':<{M_W}}  {id_header}    ok    avg ms")
    print(sep)

    all_results = {
        "timestamp": ts,
        "suite": args.suite,
        "models": models,
        "tests": [
            {"id": t["id"], "suite": t["suite"], "category": t["category"],
             "name": t["name"]}
            for t in tests
        ],
        "timeout_scale": args.timeout_scale,
        "preload_timeout": args.preload_timeout,
        "tool_context": not args.no_context,
        "runs": {},
    }

    for model in models:
        all_results["runs"][model] = {}

        print(f"  Loading {model}...", flush=True)
        if args.no_preload:
            loaded, load_s = True, 0.0
            print(f"  {model} preload skipped (--no-preload)", flush=True)
        else:
            loaded, load_s = preload_model(ollama_url, model, timeout=args.preload_timeout)
        if loaded and not args.no_preload:
            print(f"  {model} ready in {load_s:.0f}s", flush=True)
        elif not loaded:
            print(c("31", f"  {model} failed to load in {load_s:.0f}s — skipping"), flush=True)
            row = f"{model:<{M_W}}"
            for t in tests:
                row += f"  {'LOAD':>{T_W}}"
            row += f"  0/{len(tests)}"
            print(row, flush=True)
            for t in tests:
                all_results["runs"][model][t["id"]] = {
                    "status": "LOAD", "ms": None,
                    "reply": None, "tools": 0,
                    "input_tokens": None, "output_tokens": None,
                    "error": "model failed to load",
                }
            continue

        row = f"{model:<{M_W}}"
        passes = 0
        durations = []

        first_task = True
        for test in tests:
            tid = test["id"]
            timeout = test["timeout"]

            if not args.no_cleanup:
                _cleanup(test.get("cleanup", []))

            # Small delay between tasks to avoid cron session races
            if not first_task and args.task_delay > 0:
                time.sleep(args.task_delay)
            first_task = False

            text, meta, elapsed_ms, err = run_agent(
                model, test["prompt"], timeout,
                tool_context=not args.no_context,
            )

            if err == "TIMEOUT":
                status = "TIMEOUT"
            elif err:
                status = "ERR"
            else:
                try:
                    passed = test["check"](text, meta)
                    status = "PASS" if passed else "FAIL"
                except Exception as e:
                    status = "ERR"
                    err = str(e)

            if status == "PASS":
                passes += 1
                durations.append(elapsed_ms)
            elif status not in ("TIMEOUT", "LOAD", "ERR"):
                durations.append(elapsed_ms)

            STATUS_COLOR = {
                "PASS": "32", "FAIL": "31", "TIMEOUT": "33",
                "ERR": "35", "LOAD": "33",
            }
            col = STATUS_COLOR.get(status, "0")
            row += f"  {c(col, status[:T_W]):>{T_W}}"

            all_results["runs"][model][tid] = {
                "status": status,
                "ms": elapsed_ms,
                "reply": (text or "")[:500],
                "tools": _tool_calls(meta),
                "input_tokens": (meta.get("agentMeta") or {}).get("lastCallUsage", {}).get("input"),
                "output_tokens": (meta.get("agentMeta") or {}).get("lastCallUsage", {}).get("output"),
                "error": err,
            }

        avg_ms = int(sum(durations) / len(durations)) if durations else 0
        row += f"  {passes}/{len(tests):<3}  {fmt_ms(avg_ms):>8}"
        print(row, flush=True)

    print(sep)
    print()

    # Summary by suite and category
    for suite_id in suites_run:
        suite_tests = [t for t in tests if t["suite"] == suite_id]
        suite_label = "Capability Benchmark" if suite_id == "cap" else "Workflow Commands"
        print(c("36", f"{suite_label} ({suite_id}):"))

        cats = {}
        for t in suite_tests:
            cats.setdefault(t["category"], []).append(t)
        for cat, cat_tests in cats.items():
            print(f"  {cat}:")
            for t in cat_tests:
                print(f"    {t['id']:<20}  {t['name']}")

        print()
        for model in models:
            run = all_results["runs"].get(model, {})
            passes = sum(1 for t in suite_tests
                         if run.get(t["id"], {}).get("status") == "PASS")
            total = sum(1 for t in suite_tests
                        if run.get(t["id"], {}).get("status") != "SKIP")
            fails = [t["id"] for t in suite_tests
                     if run.get(t["id"], {}).get("status") in ("FAIL", "ERR", "TIMEOUT")]
            line = f"  {model:<{M_W}}  {passes}/{total}"
            if fails:
                line += f"  needs work: {', '.join(fails)}"
            print(line)
        print()

    # Write JSON
    with open(args.output, "w") as f:
        json.dump(all_results, f, indent=2)
    print(f"Results → {args.output}")
    print()


if __name__ == "__main__":
    main()
