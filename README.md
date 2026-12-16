# SMEEP

**Small Model Evaluation and Experimentation Platform**

A community project for evaluating small (≤24B) language models on real, tool-using workloads — the kind of things you'd actually run on edge hardware like a Raspberry Pi 5, a Jetson Orin Nano, or an Odroid H4. SMEEP focuses on **tool-calling reliability**, **workflow correctness**, and **honest reporting of what small models can and cannot do** on constrained devices.

SMEEP is not a leaderboard. It's a methodology, a set of reproducible benchmarks, and a growing public record of results across hardware/model combinations.

## Why SMEEP exists

Most public benchmarks measure frontier models on knowledge or reasoning tasks. They tell you little about whether a 3B–14B model can reliably:

- Pick the right tool out of 28
- Pass valid JSON arguments
- Chain two tools in sequence
- Recover from a mid-call failure
- Survive a 12-hour idle period on a power-capped board

SMEEP is designed to answer those questions, in the open, with full configs and raw output.

## What's here

```
smeep                   # CLI entry point — `./smeep run <plan> --model <model>`
smeep_runner/           # Plan runner, hardware fingerprinting, result validator
plans/                  # Declarative test plans (YAML), versioned
schemas/                # JSON Schema for plans and results
results/                # Result archive, content-addressed by plan × version × hardware × model
bench/                  # Legacy bench scripts, pre-dating the plan format
research/               # Methodology notes, quantization studies, hardware deep-dives
docs/                   # Publishing flow and design notes
```

Browse every published run on the [results page](https://agentstatelabs.github.io/SMEEP/results.html). [results/INDEX.md](results/INDEX.md) explains how the archive is laid out, including the older May 2026 runs.

## The benchmarks

- **`bench/bench-openclaw.py`** — T1–T4 tool-calling ladder.
  T1 raw inference → T2 single tool call → T3 two-step chain → T4 chain with intermediate state.
  Source of truth for model selection on a given platform.

- **`bench/bench-claw.py`** — Capability + workflow suites.
  Natural-language commands a real user would type: web research, exec, scheduling, file ops, LED control, multi-tool chains.

- **`bench/compare-bench.py`** — Diff two runs.

See [research/benchmarks/methodology.md](research/benchmarks/methodology.md) for scoring rules and prompt design.

## Validated hardware

| Platform | Notes |
|----------|-------|
| Jetson Orin Nano Super (8GB, CUDA) | Primary target. `nemotron-3-nano:4b`, `granite4.1:8b`, `qwen3.5:4b` pass T2+. |
| Odroid H4 Ultra (48GB, CPU-only) | 12–22B Q4_K_M fits in RAM but is too slow for T2+ tool calls under interactive timeouts. |
| Raspberry Pi 5 (8GB) | Host-side only — runs the agent, not the model. |

Full hardware notes in [research/hardware/](research/hardware/).

## Running a benchmark

All you need is Python 3.10+, [Ollama](https://ollama.com) and a model that supports tool calling.

```bash
pip install -r requirements.txt
ollama pull granite4.1:8b
./smeep run tool-ladder --model granite4.1:8b --github yourhandle
```

`tool-ladder` offers the model a few tools (list, read and write files, a calculator), runs the calls itself in a fresh sandbox for each test, and checks both the answer and the files left behind. To drive a board from your laptop, run `./smeep hardware > hw.json` on the board and add `--host http://<board>:11434 --hardware-file hw.json`, so the result records the board's hardware rather than the laptop's. See [docs/PLANS.md](docs/PLANS.md) to write your own plan.

Most current small models now pass all of `tool-ladder`, so it's a quick check that tool calling works on your setup. `agent-tasks` is the harder plan: finding one line in a long log, ignoring instructions planted in a file, recovering from a failed tool call, and working across many files. Run it the same way: `./smeep run agent-tasks --model granite4.1:8b --github yourhandle`.

Beyond tool calling:

| Plan | What it measures |
|------|------------------|
| `speed` | Cold load time, memory, generation speed, and prompt processing on 2k- and 5k-token prompts. Each test runs three times; timings are medians. |
| `structured-output` | JSON on request and JSON only, extraction with and without Ollama's schema constraint, `null` instead of invented fields, fixed labels, CSV, dates, unit conversion and escaping. v2 adds CSV quoting, time zones, filtering, grouping, merging records, non-ASCII names, invoices with discounts and tax, and typed table conversion. |
| `reasoning` | Word problems, calendar and clock questions, counting, probability and logic puzzles, each with one right answer. v2 adds classic traps, counting under constraints, modular arithmetic, leap years and a deduction puzzle. |
| `long-context` | Questions about a 2k–11k-token journal: find a fact at different depths, join two facts, count events, quote exactly, take the latest value, and say NOT FOUND when the answer isn't there. Loads the model with a 16k context. |

Every run now records load time, memory and tokens per second, whatever the plan.

The older `openclaw-tool-ladder` plan and the scripts in `bench/` need the [OpenClaw](https://github.com/openclaw/openclaw) tool gateway; they're kept so earlier results stay reproducible.

## Contributing

We want results from hardware we haven't tested, repros that disagree with ours, new test cases for failure modes we missed, and methodology critiques.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to submit a run, propose a new test, or open a methodology discussion. All participants are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Related projects

- [OpenClaw](https://github.com/openclaw/openclaw) — the agent/tool gateway the `mode: agent` tests in `openclaw-tool-ladder` exercise. Nothing else needs it.

## License

Apache 2.0 — see [LICENSE](LICENSE).
