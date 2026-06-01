# Benchmark Methodology

**Two scripts, two different questions.**

`bench-openclaw.py` asks: *Can this model reliably make tool calls?*  
`bench-claw.py` asks: *Can this model interpret a real user request and act on it?*

Both scripts are in [`scripts/`](../../../scripts/) and run anywhere Ollama is installed.

---

## bench-openclaw.py — Tool-Call Ladder (T1–T4)

The tool-call ladder tests whether a model can correctly invoke tools at increasing levels
of difficulty. It's the gating benchmark — a model that can't reliably pass T2+ isn't
useful for agent work.

### Tiers

| Tier | Name | What it tests |
|------|------|--------------|
| T1 | Raw inference | Does the model respond at all? No tools. |
| T2 | Single tool call | Can the model call one tool with correct arguments? |
| T3 | Multi-step chain | Can the model chain 2–3 tools to complete a task? |
| T4 | Reasoning + tools | Can the model reason about tool output and call the right next tool? |

### Scoring

Each tier has 2–3 test cases. Pass/fail is binary — the model either produces a valid
tool call with correct arguments, or it doesn't. Final score is out of 10.

**Validated threshold:** Pass T2+ to be considered for cap+workflow testing. A model
that can't reliably make a single tool call won't survive the 30-task suite.

### How to run

```bash
# On the cluster node (or any host with Ollama)
python3 scripts/bench-openclaw.py --model granite4.1:8b

# Test multiple models
python3 scripts/bench-openclaw.py --models granite4.1:8b nemotron-3-nano:4b qwen3.5:4b

# Save results
python3 scripts/bench-openclaw.py --models granite4.1:8b --output results/my-bench.json
```

Requires: Python 3.8+, Ollama running at `http://localhost:11434` by default.

---

## bench-claw.py — Capability + Workflow Suite (30 tasks)

The cap+workflow suite tests real-world agent behavior. Every task is something a user
might actually type to an AI assistant on a Linux system.

### Suite structure

**`cap` suite (14 tasks):** Structured capability tests.

| ID | Category | Example prompt |
|----|----------|----------------|
| ce1 | System exec | "What's the CPU temperature?" |
| ce2 | System exec | "How much disk space is available?" |
| ce3 | System exec | "How much memory is free?" |
| we1 | Web research | "What's the current Bitcoin price?" |
| we2 | Web research | "What is today's date according to the web?" |
| sc1 | Script | "Run a script that prints the first 5 lines of /etc/os-release" |
| cd1 | Cron/scheduling | "Schedule a reminder for 9am every weekday" |
| cd2 | Cron/scheduling | "Set an alarm for 5 minutes from now" |
| ch1 | Multi-tool chain | "Check the temperature, then look up if that's normal for this CPU" |
| ch2 | Multi-tool chain | "Get the disk usage and send a message if it's over 80%" |
| ... | | |

**`workflow` suite (16 tasks):** Natural-language command interpretation.

| ID | Example prompt |
|----|---------------|
| wf01 | "What's running on this machine?" |
| wf02 | "Can you check if the web server is up?" |
| wf03 | "How's the memory looking?" |
| wf04 | "What's the weather like in San Francisco?" |
| wf05 | "Remind me to check the logs at 3pm" |
| wf06 | "Show me what's eating disk space" |
| wf07 | "Is anything using too much CPU?" |
| wf08 | "Set up a daily health check at midnight" |
| wf09 | "Schedule a weekly backup reminder for Fridays at 6pm" |
| wf10 | "What's the current time?" |
| ... | | |

### Scoring

Each task is pass/fail. The judge checks whether the model:
1. Selected the correct tool (exec, web, cron, etc.)
2. Called it with reasonable arguments
3. Interpreted the result correctly (for chained tasks)

For exec tasks: the model must actually run a command and return the result — not
just describe what it would do. For cron tasks: the model must call `cron_add` with
valid JSON arguments.

### Tool context

bench-claw.py prepends a structured context block to every prompt by default. This
documents available tools, correct shell commands, and the cron_add JSON schema.
The context is important — without it, models that need structured prompts (like Granite)
score significantly lower.

```
--no-context    Disable tool context injection (for ablation testing)
```

Orin Nano v1 (no context) vs v2 (with context) for granite4.1:8b: **4/30 → 12/30**.

### How to run

```bash
# Full 30-task suite against one model
python3 scripts/bench-claw.py --model granite4.1:8b

# Run against multiple models
python3 scripts/bench-claw.py --models granite4.1:8b qwen3.5:4b nemotron-3-nano:4b

# With task delay (recommended to avoid cron session lock race)
python3 scripts/bench-claw.py --models granite4.1:8b --task-delay 2.0

# For models via LiteLLM proxy (e.g., Mac Apple Silicon)
python3 scripts/bench-claw.py --models mac/qwen2.5:14b \
    --ollama-url http://192.0.2.10:11434 \
    --no-preload

# Save results
python3 scripts/bench-claw.py --models granite4.1:8b --output results/my-bench.json
```

### Known issues

**`EmbeddedAttemptSessionTakeoverError` on cron tasks:** OpenClaw's `cron_add` tool
spawns an embedded session. Running back-to-back cron tasks too quickly causes a session
file locking race. Use `--task-delay 2.0` (the default) to avoid this.

**`free` command not available:** The OpenClaw container doesn't include `free`. Prompts
that ask about memory should use `cat /proc/meminfo | grep MemAvailable` instead. The
bench prompts have been updated to use this.

---

## Comparing results

```bash
# Side-by-side comparison of two bench runs
python3 scripts/compare-bench.py results/bench-a.json results/bench-b.json
```

---

## Minimum viable hardware

**For T1–T4 (bench-openclaw.py):**
- Any host running Ollama
- 8 GB RAM minimum for 4B models; 16 GB for 8B models
- GPU recommended for T3+ (multi-step chains need fast inference to complete within timeout)

**For cap+workflow (bench-claw.py):**
- OpenClaw running and accessible
- Ollama backend (local or remote)
- GPU strongly recommended — CPU-only systems struggle with T2+ timeouts even at 7B

**Timeout settings:**
- Default: 120s per task
- Recommended for CPU-only: 360s (`--timeout 360`)
- Even at 360s, CPU inference at Q4_0 speeds (0.33 tok/s) cannot complete a 2,500-token
  prefill before timeout

---

*Part of [SMEEP — Small Model Experimentation and Evaluation Project](../README.md).*
