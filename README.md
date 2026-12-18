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

## Quick start

You need Python 3.10 or newer, [Ollama](https://ollama.com), and [pipx](https://pipx.pypa.io).

```bash
pipx install git+https://github.com/agentstatelabs/SMEEP
ollama pull granite4.1:8b
smeep run tool-ladder --model granite4.1:8b --github yourhandle
```

The score prints when the run ends, and the full result is saved under `results/` in the folder you ran it from. `smeep plans` lists every plan you can run. To update SMEEP later, run the same `pipx install` with `--force`.

## The plans

| Plan | What it measures |
|------|------------------|
| `tool-ladder` | Tool calling: SMEEP offers the model a few tools (list, read and write files, a calculator), runs the calls itself in a fresh sandbox for each test, and checks both the answer and the files left behind. Most current small models pass all of it, so it's a quick check that tool calling works on your setup. |
| `agent-tasks` | Harder tool use: finding one line in a long log, ignoring instructions planted in a file, recovering from a failed tool call, and working across many files. |
| `speed` | Cold load time, memory, generation speed, and prompt processing on 2k- and 5k-token prompts. Each test runs three times; timings are medians. |
| `structured-output` | JSON on request and JSON only, extraction with and without Ollama's schema constraint, `null` instead of invented fields, fixed labels, CSV, dates, unit conversion and escaping. v2 adds CSV quoting, time zones, filtering, grouping, merging records, non-ASCII names, invoices with discounts and tax, and typed table conversion. |
| `reasoning` | Word problems, calendar and clock questions, counting, probability and logic puzzles, each with one right answer. v2 adds classic traps, counting under constraints, modular arithmetic, leap years and a deduction puzzle. |
| `long-context` | Questions about a 2k–11k-token journal: find a fact at different depths, join two facts, count events, quote exactly, take the latest value, and say NOT FOUND when the answer isn't there. Loads the model with a 16k context. |

Every run records load time, memory and tokens per second, whatever the plan. Results are only compared within one plan version: when a plan changes, its version goes up. See [docs/PLANS.md](docs/PLANS.md) to write your own plan; `smeep run` also takes a path to a plan file.

## Testing a board from your laptop

Ollama can run on the board while SMEEP runs on your laptop. Install SMEEP on both, then:

```bash
# On the board
smeep hardware > hw.json

# On the laptop, with hw.json copied over
smeep run speed --model granite4.1:8b --host http://<board>:11434 --hardware-file hw.json --github yourhandle
```

The result then records the board's hardware rather than the laptop's.

The same goes for an SSH tunnel or a proxy that makes another machine's Ollama answer on `localhost`. SMEEP checks that the model is actually running on the machine it's on, and if it isn't, it stops and asks for `--hardware-file` from the machine that runs the model.

## Testing an OpenAI-compatible server

SMEEP also speaks the OpenAI API, for models served by vLLM, llama.cpp's `llama-server`, LM Studio, or a proxy in front of them. That API doesn't say which machine runs the model, so pass the hardware of the machine that does:

```bash
# On the machine that runs the model
smeep hardware > hw.json

# Wherever SMEEP runs
smeep run speed --api openai --host http://<server>:8000/v1 --model <model id> --hardware-file hw.json
```

Over this API SMEEP gets less to record: no load time, memory or model build (pass `--quantization` to note it yourself), and it can't set the plan's context window, so make the server's at least as large. Speeds are timed by SMEEP from the streamed reply, so network and queueing count. If the server wants a key, put it in `SMEEP_API_KEY`.

## Sharing a result

Every published run is on the [results page](https://opensmeep.com/results.html). To add yours:

```bash
smeep submit results/<the path smeep run printed>
```

This checks the file, shows what will be submitted, and opens a pull request through the [GitHub CLI](https://cli.github.com/) (`gh`), from a fork if you don't have push access. Add `--dry-run` to see the steps without touching GitHub. Without `gh`, it prints the steps to do by hand. See [CONTRIBUTING.md](CONTRIBUTING.md) for what makes a useful submission.

## Hardware tested so far

| Machine | Notes |
|---------|-------|
| Jetson Orin Nano Super (8 GB, CUDA) | The main edge target. Models up to 8B at Q4_K_M; needs swap for the larger ones. |
| Mac mini (Apple M6, 16 GB) | The full model set, including 9B. |
| Mac with Apple M5 Max (36 GB) | About 2.2× the Mac mini's generation speed on the `speed` plan. |
| Odroid H4 Ultra (48 GB, CPU only) | Earlier runs: 12–22B Q4_K_M fits in RAM but is too slow for multi-step tool calls under interactive timeouts. |

Notes from earlier hardware work are in [research/hardware/](research/hardware/).

## Working from a clone

To change plans or the runner, or to rebuild the site, clone the repo instead:

```bash
git clone https://github.com/agentstatelabs/SMEEP && cd SMEEP
pip install -e .
./smeep run tool-ladder --model granite4.1:8b
```

From a clone, results are written to the repo's own `results/` folder and record the commit they ran from.

```
smeep                   # CLI entry point when running from a clone
smeep_runner/           # Plan runner, hardware fingerprinting, result validator
plans/                  # Test plans (YAML), versioned; scripts/gen-plans.py generates some of them
schemas/                # JSON Schema for plans and results
results/                # Every published run: results/<plan>/v<version>/<hardware>/<model>/
site/                   # The results site; `smeep aggregate` builds its data
docs/                   # Publishing flow and plan format
research/               # Methodology notes, quantization studies, hardware deep-dives
bench/                  # Older bench scripts that pre-date the plan format
```

The scripts in `bench/` pre-date SMEEP's plans and are kept for the record. [results/INDEX.md](results/INDEX.md) explains how the archive is laid out, including the May 2026 runs.

## Contributing

We want results from hardware we haven't tested, repros that disagree with ours, new test cases for failure modes we missed, and methodology critiques.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to submit a run, propose a new test, or open a methodology discussion. All participants are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

Apache 2.0 — see [LICENSE](LICENSE).
