# Contributing to SMEEP

SMEEP grows by accumulating **reproducible runs from real hardware**. Most contributions fall into one of four buckets:

1. **A new result** — you ran the benchmark on hardware/model combos we don't have yet.
2. **A repro that disagrees** — you ran an existing config and got a different score.
3. **A new test case** — a failure mode the current suite doesn't catch.
4. **Methodology** — scoring rules, prompt design, timeout policy, etc.

Whichever bucket, the goal is the same: more honest data on what small models actually do on constrained hardware.

## Before you start

- Read [research/benchmarks/methodology.md](research/benchmarks/methodology.md) — it spells out the scoring rules and what each test is measuring.
- Skim [results/INDEX.md](results/INDEX.md) so you know what's already covered.
- All participation is governed by the [Code of Conduct](CODE_OF_CONDUCT.md).

## Submitting a benchmark result

1. Run the relevant script (`bench/bench-openclaw.py` or `bench/bench-claw.py`) with `--out` writing to a fresh JSON file under `results/`.
2. Name the file `bench-<script>-<platform>-<YYYY-MM-DD>.json`.
3. Add a row to `results/INDEX.md` describing the hardware, model set, runtime/quantization, and anything notable (thermal throttling, OOM, timeouts).
4. Include the raw log if anything failed unexpectedly.
5. Open a PR. The body should answer:
   - What hardware/runtime/quant?
   - What's surprising vs. existing results, if anything?
   - Anything a future repro should know (firmware, kernel, env vars, power cap)?

Runs without a clear hardware spec or with a non-reproducible setup will be tagged "exploratory" rather than added to the canonical index.

## Proposing a new test

Open an issue first describing:

- The failure mode the test catches (be concrete — a real prompt that fooled a real model).
- Why existing tests miss it.
- What "pass" looks like and how it's checked.

We'd rather have a smaller suite of tests that mean something than a large one that drifts.

## Methodology changes

Anything that changes scoring or invalidates prior runs needs an issue + discussion before a PR. Past results are part of the public record — we don't silently restate them.

## Code quality

- Bench scripts are intentionally plain Python with stdlib + `requests`. Keep dependencies minimal.
- Be wary of changes that make a script faster but harder to read — the audience is people on unfamiliar hardware trying to reproduce.

## Reporting issues

Bugs, unclear docs, or methodology concerns → GitHub Issues.
Conduct concerns → see [Code of Conduct](CODE_OF_CONDUCT.md).
