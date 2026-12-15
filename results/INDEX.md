# SMEEP Results Index
## Small Model Evaluation and Experimentation Platform

To browse results, use the [results page](https://agentstatelabs.github.io/SMEEP/results.html), which is rebuilt
from this directory on every deploy.

This directory holds two distinct generations of results:

### Canonical layout (current — `smeep run` writes here)

```
results/<plan-id>/v<plan-version>/<hw-fingerprint>/<model-slug>/<YYYY-MM-DD>-<submitter>-<uuid8>.json
```

Schema-validated on every PR. Aggregation key is `(plan, version, hw, model)`,
so multiple submitters' runs on equivalent hardware cluster together
automatically. See [docs/PUBLISHING.md](../docs/PUBLISHING.md).

The [results page](https://agentstatelabs.github.io/SMEEP/results.html) lists every
canonical result; `./smeep aggregate` builds the same list locally.

### Legacy results (predate the format — kept as historical record)

Files directly in `results/` were produced
by the pre-SMEEP `bench-openclaw.py` / `bench-claw.py` scripts before the
declarative plan format and content-addressed paths existed. They are:

- **Real data** — left in place rather than restated.
- **Not schema-validated** — the validator and aggregation skip them.
- **Not directly comparable to canonical results** — methodology evolved.
  Cross-reference the methodology notes in [research/](../research/)
  before drawing conclusions.

The legacy bench scripts in [bench/](../bench/) still run and produce
these older-format JSONs; they're retained for now because they cover the
capability + workflow suites that haven't been ported to plan YAML yet.
Once those suites are ported, the legacy scripts will retire and any
future runs will land in the canonical tree.

Two legacy script families:

- **`bench/bench-openclaw.py`** — T1–T4 tool-calling ladder.
  Superseded by [`plans/openclaw-tool-ladder.yaml`](../plans/openclaw-tool-ladder.yaml).
- **`bench/bench-claw.py`** — Capability + workflow suites.
  Not yet ported to plan YAML.

---

## Orin Nano (clustercrush — Jetson Orin Nano Super 8GB, CUDA)

| File | Date | Script | Models | Notes |
|------|------|--------|--------|-------|
| `bench-final-2026-05-19.json` | 2026-05-19 | bench-openclaw.py | granite4.1:8b, nemotron-3-nano:4b, qwen3.5:4b, llama3.1:8b, llama3.2:3b | Full T1–T4 run. Established validated model set. |
| `bench-nemotron-t4fix-2026-05-20.json` | 2026-05-20 | bench-openclaw.py | nemotron-3-nano:4b | t4-summary re-test after check fix. Confirmed 9/10. |
| `bench-claw-crush-2026-05-21.json` | 2026-05-21 | bench-claw.py | granite4.1:8b, qwen3.5:4b, nemotron-3-nano:4b | First cap+workflow run. No tool context. Baseline. |
| `bench-claw-crush-v2-2026-05-25.log` | 2026-05-25 | bench-claw.py | granite4.1:8b, qwen3.5:4b, nemotron-3-nano:4b, llama3.1:8b, qwen2.5:7b, phi4-mini:3.8b | v2: tool context on, all 6 models. OLLAMA_KEEP_ALIVE=0 required for node stability — scores are lower bound. granite4.1:8b best (10/30). |

### Validated models for Orin Nano (pass T2+)
- `nemotron-3-nano:4b` — **Best overall.** 9/10 T1-T4. Strong natural-language tool use.
- `granite4.1:8b` — **Best structured.** 8/10 T1-T4. Needs explicit prompts, reliable otherwise.
- `qwen3.5:4b` — **Good web/search.** 7/10 T1-T4. Solid web tasks, weaker on chains.

---

## H4 Ultra (picollm1 — Odroid H4 Ultra, 48GB RAM, CPU-only)

| File | Date | Script | Models | Notes |
|------|------|--------|--------|-------|
| `bench-picollm1-2026-05-20.json` | 2026-05-20 | bench-openclaw.py | 12 models (4B–24B) | First H4 run. Q4_0 issues, 120s timeouts. Many false failures. |
| `bench-h4-full-2026-05-21.json` | 2026-05-21 | bench-openclaw.py | hermes3:8b, mistral-nemo:12b, qwen2.5:14b, qwen3:14b, mistral-small:22b | Corrected run: Q4_K_M, 3× timeouts (450s preload). CPU too slow for T2+ tool calls. |

### H4 finding
12–22B models on CPU cannot complete T2+ tool calls within interactive timeouts
(3× scale = 360s per task). H4 is not a proxy for Orin NX — the bottleneck is
CPU inference speed, not RAM. **H4 results excluded from published benchmarks.**

---

## Mac (Apple Silicon — Metal GPU, local dev machine)

| File | Date | Script | Models | Notes |
|------|------|--------|--------|-------|
| *(planned)* | 2026-05-21 | bench-claw.py | qwen2.5:14b, qwen3:14b, mistral-nemo:12b, hermes3:8b-q4_K_M | Functionality-only validation. Not published for speed. Tests whether 10–14B models pass tasks small models fail. |

---

## Key Findings Summary

| Capability | 3-4B models | 7-8B models | 10-14B (Mac, projected) |
|---|---|---|---|
| Single tool call | ✅ reliable | ✅ reliable | ✅ |
| Natural language → exec | ⚠️ model-dependent | ⚠️ model-dependent | TBD |
| Multi-tool chains (2-3 steps) | ❌ mostly fails | ❌ mostly fails | TBD |
| Scheduling (cron) | ⚠️ needs tool hint | ⚠️ needs tool hint | TBD |
| Web research + save | ⚠️ unreliable | ⚠️ unreliable | TBD |
| LED control | ❌ all models fail | ❌ all models fail | TBD |

*v2 note: OLLAMA_KEEP_ALIVE=0 forced by resource constraints — model reload per task penalizes scores. Treat as lower bound.*
