# Context Optimization for Small-Model Agents

**TL;DR:** OpenClaw's default context profile is 22,000+ characters per request. At
small-model inference speeds, that's 5–10 minutes of prefill before a single token is
generated. Getting to ~9,250 characters roughly halved average task time and improved
benchmark scores.

---

## Why context size matters more than you think

Every time a model receives a request, it first **reads the entire context** — system
prompt, conversation history, tool definitions, tool results — before generating a word
of response. This reading phase is called **prefill**.

Prefill is proportional to context size. Token generation speed is usually the headline
number (tokens per second for new output), but prefill at small-model speeds is where
most latency hides.

| Context size | Tokens (approx) | At 15 tok/s (Orin Nano GPU) | At 6.4 tok/s (H4 CPU) |
|-------------|:---------------:|:--------------------------:|:---------------------:|
| 22,000 chars | ~5,500 tok | 6.1 min | 14.3 min |
| 9,250 chars | ~2,300 tok | 2.6 min | 6.0 min |
| Lean 6,000 chars | ~1,500 tok | 1.7 min | 3.9 min |

*On a GPU at 15 tok/s this is still substantial — 2.6 minutes of prefill before the model
starts responding. At CPU speeds it's the entire timeout budget.*

The 120-second benchmark timeout assumes a GPU. On CPU, even Q4_K_M at 6.4 tok/s can't
complete a 5,500-token prefill before timeout. This is the hidden reason why the
Odroid H4 Ultra (48 GB RAM, CPU-only) failed every agent task above T1 — see
[H4 Ultra hardware notes](hardware/h4-ultra.md).

---

## What's in OpenClaw's default context

OpenClaw's context includes:

| Component | Approx size | Notes |
|-----------|:-----------:|-------|
| System prompt (SOUL.md) | 3,000–8,000 chars | Identity, rules, capabilities |
| Tool definitions | 4,000–6,000 chars | JSON schema for every registered tool |
| Channel state | 1,000–3,000 chars | Conversation history, thread metadata |
| Tool results (previous turn) | 0–5,000 chars | Full tool output, verbatim |
| User prompt | 100–500 chars | The actual request |

An untuned SOUL.md combined with verbose tool definitions easily reaches 22,000+ characters.

---

## What we changed

### 1. Trimmed SOUL.md

The default OpenClaw SOUL.md includes extensive identity framing, behavioral rules,
output formatting instructions, and channel-specific guidance. For small-model benchmarking
on a compute-constrained node, most of this is wasted tokens.

**Kept:** Tool use instructions, output format, basic identity.  
**Removed:** Extended personality framing, greeting instructions, verbose capability lists.

Result: ~4,000 chars → ~1,200 chars for the system prompt component.

### 2. Selective tool registration

OpenClaw registers all available MCP tools in every context. On the full PicoCluster
deployment this is 15–20 tools with JSON schemas. Each schema is 200–500 characters.

For the SMEEP benchmark context, we register only the tools actually tested:
`exec`, `web_search`, `cron_add`, `read_file`, `write_file`.

Result: ~6,000 chars → ~2,500 chars for tool definitions.

### 3. Tool output truncation

Some tools return verbose output. A `web_search` result can be 3,000+ characters of
HTML-stripped text. An `exec` call to `dmesg` can be thousands of lines.

**Strategy:** Truncate tool output at 1,500 characters in the context. The model gets
the beginning of the output — usually sufficient for summarization tasks. Full output
is available in the conversation history but not re-injected each turn.

### 4. Tool context prefix (bench-claw.py)

Rather than extending the system prompt, bench-claw.py prepends a short structured
context block to each user prompt:

```
[OpenClaw context — tools available to you]
Shell exec tool — useful commands:
  Memory : cat /proc/meminfo | grep -E 'MemTotal|MemAvailable'
  ...
Scheduling (cron_add tool) — JSON schema:
  {"schedule": "<cron expr>", ...}
```

This 400-character block replaces implicit knowledge about available tools. For models
that need explicit instruction (particularly Granite), this tripled benchmark scores.

---

## Benchmark impact

**bench-claw.py v1 (no tool context) vs v2 (tool context), Orin Nano:**

| Model | v1 score | v2 score | Delta |
|-------|:--------:|:--------:|:-----:|
| granite4.1:8b | 4/30 | 12/30 | +8 |
| nemotron-3-nano:4b | 8/30 | 12/30 | +4 |
| qwen3.5:4b | 7/30 | 9/30 | +2 |

Granite's jump from 4 to 12 is almost entirely explained by the tool context prefix.
Without it, Granite often described what it would do rather than calling a tool.
With it, Granite reliably selects the correct tool and arguments.

---

## Practical guidelines

**If you're running OpenClaw on an 8 GB Jetson:**

1. Keep SOUL.md under 2,000 characters for active-inference roles
2. Register only tools the agent actually uses
3. Set `OLLAMA_KEEP_ALIVE=30m` to avoid model reload between tasks
4. Use lean prompts — small models don't benefit from elaborate preambles

**If you're benchmarking:**

1. Run bench-claw.py with `--no-context` to get a baseline, then with context to see the delta
2. The delta tells you how much the model depends on explicit tool documentation
3. High delta = model needs structured prompts; low delta = model infers from context

**If you're on CPU-only hardware:**

The context optimization numbers above matter a lot more. On a GPU, cutting context from
5,500 to 2,300 tokens saves ~3.5 minutes — annoying but survivable. On CPU at 6.4 tok/s,
the same cut is the difference between completing within timeout (360s) and not.

---

## Measuring your own context size

```bash
# Check what OpenClaw is actually sending to Ollama
# (requires LiteLLM access logging or Ollama verbose mode)
OLLAMA_DEBUG=1 ollama serve 2>&1 | grep "num_prompt_tokens"

# Or via LiteLLM
# In litellm/config.yaml:
# general_settings:
#   log_raw_request_response: true
```

The `num_prompt_tokens` value in Ollama debug output is the actual token count for the
full prefill, including system prompt, history, and tools.

---

*Part of [SMEEP — Small Model Evaluation and Experimentation Platform](README.md).*  
*See also: [Quantization guide](quantization.md) · [Hardware: Orin Nano](hardware/orin-nano.md)*
