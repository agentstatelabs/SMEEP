# SMEEP — Small Model Experimentation and Evaluation Project

A living collection of findings from running small-model AI agents on real hardware.
Every result here is reproducible. Every script is in this repo.

This is not marketing material. It's a lab notebook — honest about failures, clear
about methodology, open to correction.

**The PicoCluster Claw is the SMEEP reference platform** — a two-node appliance
(Jetson Orin Nano CUDA + Raspberry Pi 5) that gives a consistent, always-on substrate
for this work. But the scripts run anywhere Ollama does. If you've run them on your
hardware, [contribute your results](../../CONTRIBUTING.md).

---

## What's here

### Foundations
- **[Quantization guide](quantization.md)** — Q4_0 vs Q4_K_M vs Q8_0: what they are,
  why the CPU performance cliff is 19×, and the practical rule for which to use where.
  Includes the AVX-512 VNNI explanation and measured data from real hardware.

- **[Context optimization](context-optimization.md)** — Why OpenClaw's default context
  (~22,000 chars) crushes small models, how we got to a lean 9,250-char profile, and
  what each reduction actually did to benchmark scores.

### Benchmarks
- **[Methodology](benchmarks/methodology.md)** — How the T1–T4 and cap/workflow
  benchmarks work, what each tier tests, and how to run them yourself.

- **[Orin Nano — May 2026](benchmarks/orin-nano-2026-05.md)** — Full T1–T4 and
  capability/workflow results for the Jetson Orin Nano Super 8GB. Granite 10/10.
  Nemotron 7/10. Where small models hit the wall.

- *(coming)* Mac Apple Silicon — 10–14B model capability vs. 4–8B. Does model size
  move the needle on the tasks small models fail?

### Hardware
- **[Jetson Orin Nano](hardware/orin-nano.md)** — CUDA inference characteristics,
  power envelope, model fit guide, what quantizations work.

- **[Odroid H4 Ultra](hardware/h4-ultra.md)** — CPU-only inference findings. Why
  48 GB of RAM isn't enough without a GPU for agent work. The Q4_0 wall.

- *(coming)* Mac Apple Silicon — Metal GPU inference, 10–14B sweet spot.

---

## How to contribute

Found something we got wrong? Ran this on different hardware? Got results we should add?

See **[CONTRIBUTING.md](../../CONTRIBUTING.md)** — the short version:

1. Fork the repo
2. Add your results or corrections under `docs/research/`
3. Include: hardware, date, exact commands used, and raw numbers
4. Open a PR

You don't need to write a full document. A single table of numbers with the hardware
spec and the command you ran is enough. We'll incorporate it.

---

## Scripts

All benchmark scripts are in [`scripts/`](../../scripts/):

| Script | What it tests | How to run |
|--------|--------------|-----------|
| `bench-openclaw.py` | T1–T4 tool-calling ladder | See [methodology](benchmarks/methodology.md) |
| `bench-claw.py` | Capability + workflow (30 tasks) | See [methodology](benchmarks/methodology.md) |
| `compare-bench.py` | Side-by-side result comparison | `python3 compare-bench.py a.json b.json` |

---

---

*SMEEP — Small Model Experimentation and Evaluation Project*  
*Started May 2026 · [PicoCluster](https://picocluster.com) · [Contribute](../../CONTRIBUTING.md)*
