# SMEEP

**Small Model Experimentation and Evaluation Project**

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

See [results/INDEX.md](results/INDEX.md) for the current results catalog.

## The benchmarks

- **`bench/bench-openclaw.py`** — T1–T4 tool-calling ladder.
  T1 ping → T2 single tool → T3 JSON args → T4 multi-step chain.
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

```bash
cd bench
python3 bench-openclaw.py --models granite4.1:8b,nemotron-3-nano:4b,qwen3.5:4b \
  --host http://<your-ollama-host>:11434 \
  --out ../results/myrun.json
```

The bench scripts speak to an Ollama-compatible HTTP endpoint and expect the [OpenClaw](https://github.com/openclaw/openclaw) tool gateway in front of it. You can point them at any compatible stack.

## Contributing

We want results from hardware we haven't tested, repros that disagree with ours, new test cases for failure modes we missed, and methodology critiques.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to submit a run, propose a new test, or open a methodology discussion. All participants are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Related projects

- [PicoCluster Claw](https://github.com/picocluster/PicoCluster-Claw) — the hardware/software appliance SMEEP was extracted from. Ships a validated SMEEP model set on a 2-node cluster.
- [OpenClaw](https://github.com/openclaw/openclaw) — the agent/tool gateway the bench scripts exercise.

## License

Apache 2.0 — see [LICENSE](LICENSE).
