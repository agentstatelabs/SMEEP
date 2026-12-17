# Publishing Results

SMEEP results are **machine-generated JSON files** committed to this repo at
content-addressed paths. The publish flow is designed so that no two runs can
overwrite each other, and so that runs of the same plan + model + hardware
naturally cluster together for aggregation.

## TL;DR

```bash
# 1. Run a plan
smeep run tool-ladder \
  --model granite4.1:8b \
  --github yourhandle
# Model on another machine? Run `smeep hardware > hw.json` there, then add
#   --host http://<board>:11434 --hardware-file hw.json

# 2. The result is written to results/<plan>/v<ver>/<hw>/<model>/<date>-<you>-<uuid8>.json
#    (under the folder you ran it from, or the repo's results/ in a clone)

# 3. Open a PR with that one file. CI validates schema and metadata.
smeep submit results/<plan>/v<ver>/<hw>/<model>/<file>.json
```

That's the whole flow. Sections below explain *why* it's shaped that way.

## How filenames are chosen

```
results/<plan-id>/v<plan-version>/<hw-fingerprint>/<model-slug>/<YYYY-MM-DD>-<submitter>-<uuid8>.json
```

| Segment | Source | Why |
|---|---|---|
| `<plan-id>` | plan YAML | Locks the test suite this result speaks to. |
| `v<plan-version>` | plan YAML | When the plan changes, old results stay valid under their old version; new results land under the new version. No silent restatement. |
| `<hw-fingerprint>` | auto-detected | Deterministic slug. Two users on equivalent hardware produce the same fingerprint and their runs aggregate. |
| `<model-slug>` | `--model` | One directory per model variant. |
| `<YYYY-MM-DD>` | run start time | Sortable. |
| `<submitter>` | `--github` / `--submitter` | Attribution and a quick visual scan of who contributed. |
| `<uuid8>` | first 8 chars of `result_id` | Guarantees uniqueness — no two runs collide. |

You never type a filename. `smeep run` produces it. Re-running the same test
on the same hardware writes a *sibling* file, never an overwrite.

## Aggregation

Group key is `(plan_id, plan_version, hardware_fingerprint, model_id)`.
The SMEEP site and the `smeep aggregate` command (not in this prototype yet)
walk the `results/` tree and produce, for each group:

- `n` — number of submitted runs
- per-test pass rate across all submitters
- median + p95 duration per test
- a list of submitters with links to their individual JSONs

This means **disagreements become visible automatically.** If two users on
the same hardware get materially different scores, the aggregation surfaces
it; nobody has to spot it by eye.

## Hardware fingerprint

`smeep run` synthesizes a fingerprint from board, RAM tier, and accelerator
(e.g. `orin-nano-super-8gb-cuda12-6`). You can inspect it:

```bash
smeep hardware
```

When you publish, `smeep submit` shows the detected fingerprint and asks you
to confirm. If detection is wrong — say your board reports a generic name
and you want to be more specific — override with
`--hardware-id orin-nano-super-8gb-cuda12-6`.

**Why this matters:** two users on identical Orin Nanos at the same quant
must produce the *same* fingerprint or their runs won't aggregate. Pick a
fingerprint with the same level of detail others on your platform use.
Check existing directories under `results/` for prior art before overriding.

### Cloud / hosted models

For plans run against hosted providers (Anthropic, Google, OpenAI-compatible
endpoints), the "hardware" is the provider+model — there's nothing physical
to fingerprint. Convention:

```
cloud-<provider>-<model-slug>
```

Examples: `cloud-anthropic-opus-4-7`, `cloud-openai-gpt-5`,
`cloud-google-gemini-2-5-pro`. Aggregation still keys on
`(plan, version, fingerprint, model)` — cloud runs naturally cluster by
provider+model, datacenter variance disappears (the right answer; you don't
care which region served you).

Self-hosted or third-party OpenAI-compatible deployments (vLLM, Together,
Groq, etc.) are distinguished by the recorded `runtime.endpoint` field, not
by fingerprint — same model on Together vs. self-hosted vLLM aggregates
together unless you explicitly differentiate via the fingerprint.

## Runtime

The `runtime.name` enum in v2 results identifies the family that served
the call:

| `name` | `endpoint` | When to use |
|---|---|---|
| `ollama` | optional (defaults to localhost) | Local Ollama, including remote Ollama at `http://crush:11434/v1`. |
| `openai-compatible` | **required** | OpenAI itself, vLLM, Together, Groq, anything speaking the OpenAI Chat Completions API. The endpoint distinguishes deployments. |
| `anthropic` | omitted | First-party Anthropic API. |
| `google` | omitted | First-party Gemini API. |

If you need a runtime not in the enum, propose an addition via a methodology
PR — don't sneak it into an existing bucket.

## Extensions (plan field)

Plans can carry consumer-specific data the SMEEP validator ignores. Two
slots: a top-level `extensions:` block and a per-test `extensions:` block.

```yaml
plan:
  id: my-plan
  ...
tests:
  - id: t1
    ...
    extensions:
      threadweaver:
        favorite: true
extensions:
  threadweaver:
    ui_color: blue
```

Conventions:
- One key per consumer (e.g. `threadweaver`, `openclaw`). Don't put bare
  keys directly under `extensions`.
- `extensions` content is **opaque to SMEEP** — the validator passes, the
  registry stores them, aggregation ignores them.
- If a publish flow wants to strip extensions (e.g. promote a TW draft to
  the public library without TW-only UI metadata), it does so before
  opening the PR.

There's no `extensions` field on result schemas yet. If a consumer needs
result-time metadata, propose it as a methodology PR rather than
free-texting into `submitter.notes`.

## Plan registry

Plans are registered — every plan referenced by a result must exist in
`plans/` at the matching version. New plans go through PR review.

Why: this stops "two users submit nearly-identical custom plans under
different IDs and never aggregate." If you have a new test idea, open a
plan PR first (it's short), then submit results against the merged plan.

## What CI checks on every PR

When you open a results PR, GitHub Actions runs:

1. **JSON Schema validation** against the versioned schema named by the
   result's own `schema_version` (`schemas/result.schema.v2.json`, …).
2. **Plan existence**: the `plan.id` + `plan.version` referenced must
   exist in `plans/`.
3. **Filename matches metadata**: path segments must match `plan.id`,
   `plan.version`, `hardware.fingerprint`, and `model.id`. Catches
   misplaced files.
4. **UUID uniqueness**: no existing result file uses the same `result_id`.
5. **A summary comment** is posted with parsed metadata (plan, model,
   hardware, score) so reviewers can confirm at a glance.

If all checks pass, the PR is a rubber-stamp merge.

## What if my run errored or timed out?

Submit it anyway. Errors and timeouts are signal — they tell us a model
can't keep up on that hardware. The result file records them with `ERR`
or `TIMEOUT` status. The aggregation view shows error rate alongside
pass rate.

## What you should NOT do

- **Do not hand-edit a result JSON.** Re-run instead.
- **Do not rename the file.** The canonical path is part of the contract.
- **Do not submit results against an unregistered plan id.** Register the plan first.
- **Do not delete other people's results.** Even outliers — that's data.

## Schema versions

Results carry a `schema_version` field. Schemas are stored as versioned
files (`schemas/result.schema.v1.json`, `result.schema.v2.json`, …) and
the validator dispatches to the right one based on the field. Old results
stay valid under their original schema — no silent restatement.

Bump rules:
- **Additive** (new optional field): no bump.
- **New enum value** in a required field: bump.
- **Required field added / removed / renamed**: bump.
- **Semantics changed without a shape change**: bump and document.

## Open follow-ups

The following pieces are designed but not built yet:

- ThreadWeaver "Publish" button — same flow as `smeep submit`, UI-driven (see [threadweaver-plans.md](threadweaver-plans.md))
- `smeep aggregate` — produces the per-group rollup the website renders
