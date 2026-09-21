# Contributing to SMEEP

SMEEP grows by accumulating **reproducible runs from real hardware**. Most contributions fall into one of four buckets:

1. **A new result** — you ran a plan on a hardware/model combination we don't have yet.
2. **A repro that disagrees** — you ran an existing config and got a different score.
3. **A new test case** — a failure mode the current plans don't catch.
4. **Methodology** — scoring rules, prompt design, timeout policy, etc.

Whichever bucket, the goal is the same: more honest data on what small models actually do on constrained hardware.

## Where things happen

**GitHub is canonical.** Issues, pull requests, and the result archive all live at
[github.com/agentstatelabs/SMEEP](https://github.com/agentstatelabs/SMEEP). There is a
GitLab copy on our own infrastructure, but it is a downstream mirror — don't send work there.

## Before you start

- Read [research/benchmarks/methodology.md](research/benchmarks/methodology.md) — it spells out the scoring rules and what each test is measuring.
- Skim [results/INDEX.md](results/INDEX.md) so you know what's already covered.
- Read [docs/PUBLISHING.md](docs/PUBLISHING.md) — it explains the result path layout and why it's shaped that way.
- All participation is governed by the [Code of Conduct](CODE_OF_CONDUCT.md).

## Submitting a result

You need Ollama and a model. Agent-mode tests additionally need the
[OpenClaw](https://github.com/openclaw/openclaw) CLI; without it they report `SKIP`
rather than failing, so you can contribute inference-mode results with Ollama alone.

```bash
# 1. Run a plan. The result lands at a canonical path — you never name the file.
./smeep run openclaw-tool-ladder \
  --model granite4.1:8b \
  --host http://localhost:11434/v1 \
  --github yourhandle

# 2. Validate and open a PR.
./smeep submit results/<the path it printed>
```

`smeep submit` needs the [`gh`](https://cli.github.com/) CLI. Without it, it prints
manual fork-and-PR steps instead.

Your PR should answer, in the body:

- What hardware, runtime, and quantization?
- What's surprising versus existing results, if anything?
- What should a future repro know — firmware, kernel, env vars, power cap?

CI validates the schema, checks the plan is registered, confirms the path matches the
file's own metadata, and enforces `result_id` uniqueness. It posts the parsed metadata
as a comment so reviewers can confirm at a glance. If it's green, the PR is a
rubber-stamp merge.

**Errored and timed-out runs are worth submitting.** A model that can't finish on your
board is a real finding — the archive records error rate alongside pass rate.

Runs without a clear hardware spec, or with a setup nobody could reproduce, get tagged
"exploratory" rather than entering the canonical index.

### Don't

- **Hand-edit a result JSON.** Re-run instead.
- **Rename a result file.** The canonical path is part of the contract.
- **Submit against an unregistered plan.** Register the plan first (below).
- **Delete other people's results.** Even outliers — that's data.

## Proposing a new test

New tests go in a plan under `plans/`. Every result references a registered plan at a
pinned version, which is what stops two people running near-identical private plans and
never aggregating.

Open an issue first describing:

- The failure mode the test catches — be concrete, a real prompt that fooled a real model.
- Why existing tests miss it.
- What "pass" looks like and how it's checked.

We'd rather have a smaller suite of tests that mean something than a large one that drifts.

## Methodology changes

Anything that changes scoring or invalidates prior runs needs an issue and discussion
before a PR. Past results are part of the public record — we don't silently restate them.
In practice this usually means a **new plan version** rather than an edit: old results
stay valid under the version they were run against.

## Code quality

- The runner is plain Python — stdlib plus PyYAML. Keep dependencies minimal.
- Legacy scripts in `bench/` predate the plan format and are kept for the suites not yet
  ported. Prefer adding to `plans/` over extending them.
- Be wary of changes that make a script faster but harder to read — the audience is
  people on unfamiliar hardware trying to reproduce a number.

## Reporting issues

Bugs, unclear docs, or methodology concerns → [GitHub Issues](https://github.com/agentstatelabs/SMEEP/issues).

Conduct concerns → a private address, see the [Code of Conduct](CODE_OF_CONDUCT.md).
