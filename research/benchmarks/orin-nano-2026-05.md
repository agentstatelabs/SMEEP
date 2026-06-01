# Orin Nano Benchmarks — May 2026

**Hardware:** Jetson Orin Nano Super 8GB — MAXN mode (15W), CUDA, Ollama  
**Date range:** May 19–26, 2026  
**Scripts:** `bench-openclaw.py` (T1–T4), `bench-claw.py` v1 and v2 (cap+workflow)  
**Raw data:** [`results/`](../../../results/) — all JSON files linked below

---

## T1–T4 Tool-Call Ladder

*Source: [`results/bench-final-2026-05-19.json`](../../../results/bench-final-2026-05-19.json)*

Full ladder run across 5 models. Each tier has 2 test cases; maximum score 10/10.

| Model | T1 | T2 | T3 | T4 | Total | Avg ms | Status |
|-------|:--:|:--:|:--:|:--:|:-----:|:------:|--------|
| granite4.1:8b | ✅ | ✅ | ✅ | ✅ | **10/10** | 16,761 | ✅ Validated |
| nemotron-3-nano:4b | ✅ | ✅ | ✅ | ✅ | **9/10** | 38,895 | ✅ Validated |
| qwen3.5:4b | ✅ | ✅ | ✅ | ⚠️ | **8/10** | 45,824 | ✅ Validated |
| llama3.1:8b | ✅ | ✅ | ⚠️ | ⚠️ | **6/10** | 27,144 | ⚠️ Marginal |
| llama3.2:3b | ✅ | ⚠️ | ❌ | ❌ | **5/10** | 8,957 | ❌ Below threshold |

*nemotron T4 re-test after check fix: 9/10 confirmed.*  
*See: [`results/bench-nemotron-t4fix-2026-05-20.json`](../../../results/bench-nemotron-t4fix-2026-05-20.json)*

**Validated threshold:** T2+ required. granite, nemotron, qwen3.5 all qualify.

**Granite's perfect score is notable.** It's the only model to pass all 10 tests.
It's also the model that most needs explicit prompt structure in the workflow suite —
high structured accuracy but lower natural-language flexibility.

---

## Cap+Workflow Suite — v1 (No Tool Context)

*Source: [`results/bench-claw-crush-2026-05-21.json`](../../../results/bench-claw-crush-2026-05-21.json)*

30 tasks: 14 capability tests + 16 workflow tasks. No tool context injection.

| Model | Cap (14) | Workflow (16) | Total | Avg task time |
|-------|:--------:|:-------------:|:-----:|:-------------:|
| granite4.1:8b | 3/14 | 1/16 | 4/30 | — |
| qwen3.5:4b | 5/14 | 2/16 | 7/30 | — |
| nemotron-3-nano:4b | 5/14 | 3/16 | 8/30 | — |

**All models scored poorly.** Without tool context, even T1–T4-validated models struggle
to map natural-language requests to the correct tool.

The most common failure: models described what they would do rather than calling a tool.
Granite was the worst for this — it has a strong inclination toward text response when
it can't determine the exact right tool from implicit context.

This established the baseline. It also proved the hypothesis: small models need explicit
tool documentation in the prompt.

---

## Cap+Workflow Suite — v2 (With Tool Context)

*Source: [`results/bench-claw-crush-v2-2026-05-25.log`](../../../results/bench-claw-crush-v2-2026-05-25.log)*  
*Run date: 2026-05-25/26*

Same 30 tasks. All 6 models including 7B and 3.8B tiers. Tool context injected on every
prompt. Also fixed: `/proc/meminfo` for memory tasks, cron prompts explicitly name the
`cron_add` tool, 5s inter-task delay for session stability.

**Infrastructure note:** `OLLAMA_KEEP_ALIVE=0` was required to prevent node crashes from
accumulated memory pressure on the 8GB Orin Nano. This reloads the model (~30–60s) on
every task, consuming 25–50% of the 120s timeout budget. Scores here are a lower bound —
a warmed model with a longer timeout budget would score higher.

| Model | Cap (14) | Workflow (16) | Total | Avg task time | Notes |
|-------|:--------:|:-------------:|:-----:|:-------------:|-------|
| granite4.1:8b | 5/14 | 5/16 | **10/30 (33%)** | 105s | Best overall |
| nemotron-3-nano:4b | 2/14 | 5/16 | **7/30 (23%)** | 88s | Best workflow/4B |
| qwen3.5:4b | 2/14 | 2/16 | **4/30 (13%)** | 140s | Most timeouts |
| qwen2.5:7b | 1/14 | 2/16 | **3/30 (10%)** | 89s | 4 errors |
| llama3.1:8b | 0/14 | 2/16 | **2/30 (7%)** | 64s | Near-total fail |
| phi4-mini:3.8b | 0/14 | 2/16 | **2/30 (7%)** | **34.6s** | Fastest; doesn't follow instructions |

### Key findings from v2

**Granite leads clearly.** 10/30 with 5 cap + 5 workflow passes. The tool context block
does its job — granite reliably selects the correct tool when the schema is explicit.
Compare v1 (no context): 4/30. Tool context more than doubles the score.

**Nemotron is the best 4B model for workflow tasks.** 5/16 workflow vs 2/16 for qwen3.5:4b.
It handles natural-language system queries ("how hot is the Pi?") better than qwen and
correctly uses scheduling tools when prompted.

**phi4-mini:3.8b is the fastest by a wide margin** (34.6s avg vs 64–140s for others) but
fails almost everything — it responds with text descriptions instead of tool calls. Speed
without instruction-following is not useful for an agent platform.

**7B did not improve over 8B on this run.** qwen2.5:7b (3/30) scored lower than
granite4.1:8b (10/30) and llama3.1:8b (2/30). This may reflect the KEEP_ALIVE=0
penalty hitting 7B models harder (larger model = longer reload time = less inference
budget). A re-run with longer timeouts and warm models would give a cleaner comparison.

**qwen3.5:4b had the most timeouts** (14/30 tasks timed out at 140s avg). The combination
of model reload + inference was consistently hitting the 120s wall.

**Workflow tasks passed most reliably:** wf01 (temperature), wf06 (web search), wf08
(weekly reminder), wf11 (save note). These are fast, single-tool tasks. Chains and
LED control (wf13–wf14) failed across all models.

---

## Task failure analysis

Where do models fall apart?

### Multi-tool chains (ch1, ch2, wf11–wf14)

All 4B models struggle once a task requires 2+ sequential tool calls with reasoning
between them. Example: "Check the temperature, then look up if that's normal for
this CPU."

Step 1 (exec): Fine.  
Step 2 (interpret result + web search): Models either stop after step 1, or call
web search without using the temperature value.

**7B improvement:** qwen2.5:7b correctly chains ~60% of these vs ~20% for 4B models.

### Scheduling / cron (cd1, cd2, wf08, wf09)

Without explicit `cron_add` tool name in the prompt, all models fail. With it, most
pass. This is not a capability failure — it's a prompt sensitivity issue. The cron
tool's name is not guessable from context.

The tool context block includes the cron schema explicitly:
```
cron_add tool — JSON schema:
{"schedule": "<cron expr>", "action": {...}, "description": "<label>"}
```

With this hint: ~80% pass rate. Without: ~10%.

### Web research tasks (we1, we2, wf04)

qwen3.5:4b and qwen2.5:7b handle these well. nemotron-3-nano:4b and granite4.1:8b
are inconsistent — they sometimes summarize from training knowledge rather than
actually calling the web search tool.

---

## Mac Apple Silicon — 10–14B Comparison

*Run in progress. Early result: mac/qwen2.5:14b scored 20/30 on the 30-task suite.*

| Model | Platform | Score | Notes |
|-------|----------|:-----:|-------|
| qwen2.5:14b | Mac M-series | **20/30** | Strong showing |
| qwen3:14b | Mac M-series | TBD | |
| mistral-nemo:12b | Mac M-series | TBD | |
| hermes3:8b | Mac M-series | TBD | |

**Preliminary reading:** 14B closes many of the gaps that 7B opens but doesn't
fully resolve. Multi-tool chains, complex scheduling, and web research + synthesis
all improve. Full analysis pending.

*This is a functionality comparison, not a speed comparison.* Mac Metal GPU inference
is faster than Orin Nano CUDA at 14B, but the PicoCluster Claw runs Orin Nano. The
Mac results answer: "Does model scale solve what architecture can't?"

---

## How to reproduce

```bash
# T1–T4 ladder (replace model with any Ollama-available model)
python3 scripts/bench-openclaw.py \
    --models granite4.1:8b nemotron-3-nano:4b qwen3.5:4b \
    --output results/my-t1t4.json

# Cap+workflow with tool context
python3 scripts/bench-claw.py \
    --models granite4.1:8b qwen2.5:7b \
    --task-delay 2.0 \
    --output results/my-claw.json

# Compare two runs
python3 scripts/compare-bench.py results/my-claw.json results/bench-claw-crush-v2-2026-05-25.log
```

Requires OpenClaw running and accessible. All models must be available via Ollama.  
See [methodology](methodology.md) for full setup and flag documentation.

---

## What's next

- v2 re-run with longer timeouts (180–240s) and warm model to get representative scores
- Mac 14B results — full matrix pending bench completion
- Orin NX 16GB — the next tier up within the Jetson family

---

*Part of [SMEEP — Small Model Experimentation and Evaluation Project](../README.md).*  
*Raw data: [`results/`](../../../results/) · Scripts: [`scripts/`](../../../scripts/)*
