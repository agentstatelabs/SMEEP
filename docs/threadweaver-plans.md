# ThreadWeaver Plans — Design

> **Status:** design draft. No TW code shipped yet.
> **Ownership:** TW owns the runner, storage, and authoring UI. SMEEP owns the
> plan/result schemas, the public plan library, the results archive, and the
> validation CI. SMEEP integration in TW is **opt-in** — TW Plans work fully
> without ever touching SMEEP.

## Goal

Give a ThreadWeaver user a one-click way to:

1. **Author** a plan (a named set of prompts + expected behaviors).
2. **Save / load** plans locally; optionally **import** from the public SMEEP library.
3. **Execute** a plan against any configured TW model (Ollama, Anthropic, OpenAI, Google, OpenAI-compatible).
4. **Inspect** the result.
5. **Publish** the result to SMEEP (when the run is SMEEP-conformant).

The plan format is **TW-superset of SMEEP YAML** — TW reads and writes
[SMEEP plan v1](../schemas/plan.schema.json), and may add fields under the
reserved `extensions.threadweaver:` namespace that SMEEP's validator
ignores. This way: anything TW saves can be published to SMEEP after a
conformance check; anything SMEEP publishes runs natively in TW.

## Vocabulary (TW ↔ SMEEP mapping)

| TW term | SMEEP term | Notes |
|---|---|---|
| Plan | Plan | Same artifact, same YAML. TW may add `extensions.threadweaver:` blocks. |
| Task | Test | A single `tests[]` entry: prompt + checks. |
| Run | Run | An execution of a plan against a (model, runtime). Produces a Result. |
| Result | Result | When TW publishes, the JSON conforms to [result v2](../schemas/result.schema.v2.json). |
| Library | `plans/` in SMEEP repo | The public registered plan library, served read-only to TW. |

## Ownership split

| Concern | Owner | Why |
|---|---|---|
| Plan/result schemas | SMEEP | Conformance is the standard. Versioned per [PUBLISHING.md §Schema versions](PUBLISHING.md#schema-versions). |
| Public plan library | SMEEP | One registered place, PR-reviewed. |
| Results archive | SMEEP | Content-addressed, aggregated. |
| Validation CI | SMEEP | Run on every PR. |
| Plan authoring / editing | TW | Native UI; persisted in `$TW_DATA`. |
| Plan execution | TW | Uses TW's provider stack — Anthropic, OpenAI, Google, Ollama, OpenAI-compatible, BYOK. |
| Run/result storage | TW | Native; uses SMEEP result shape so it's publishable. |
| Publish flow | TW (UI) → SMEEP (PR) | TW prepares; SMEEP validates and merges. |
| Headless / CI runner | SMEEP (`smeep run` CLI) | Kept for non-TW contributors and spec testability. |

## User flows

### 1. Browse the public SMEEP library

TW fetches the plan list from a SMEEP source (see [Library distribution](#library-distribution))
and renders a searchable table: name, description, # of tasks, backends
required, last updated, # of canonical results.

Clicking a plan opens a detail view with the YAML, the task list, and a
**Run** button.

### 2. Run a plan (library or local)

User clicks **Run** → picks a configured TW model → optional notes →
**Start**.

TW's native runner walks the tests, calling out through TW's existing
provider stack. Output streams into a run-detail view: live status per
task, durations, reply previews, the verdict.

When the run finishes:
- The result is saved in TW's local store as SMEEP-conformant JSON.
- Summary is shown (score, by-tier).
- Actions: **Publish to SMEEP** (if conformant) and **Save as draft**.

### 3. Author a custom plan

**New Plan** → form for plan metadata + a task editor (repeating section
per task: id, prompt, checks). Checks are picked from the six declarative
kinds (`contains`, `any_contains`, `json_object`, `min_tool_calls`,
`file_contains`, `file_exists`).

TW-specific niceties (UI hints, favorites, color tags) go under
`extensions.threadweaver:`. They round-trip with `smeep run` (which
ignores them) and survive PR import.

The plan is **immediately runnable**, but **not publishable** until it's
registered in the SMEEP `plans/` directory via a PR.

### 4. Promote a custom plan to the SMEEP library

From a saved custom plan, **Promote** opens a pre-filled PR against
`agentstatelabs/SMEEP`:

- Branch: `plan/<plan-id>-v<version>`
- File: `plans/<plan-id>.yaml`
- TW strips its `extensions.threadweaver:` block before opening the PR
  (configurable — some extensions are useful to keep). The "stripped"
  version is what reviewers see.

Uses `gh` when available; falls back to opening a pre-filled GitHub URL.

### 5. Publish a result

From a finished run, **Publish to SMEEP**:

1. **Conformance check.** Is the runtime in the SMEEP enum? Is the
   fingerprint set? Schema-validate the result locally.
2. **Confirm the fingerprint** (especially for cloud — `cloud-anthropic-opus-4-7`).
3. **Write to canonical path** `results/<plan>/v<ver>/<hw>/<model>/<date>-<submitter>-<uuid8>.json`.
4. **Open PR.**

If the result fails conformance (e.g. a runtime SMEEP doesn't accept), TW
shows the user *what* fails and offers to either keep the result private
or open a methodology issue against SMEEP to propose the missing piece.

## Execution

### Runner

TW's runner is **native** — Python module living in TW's backend. It
walks the plan, fans out to TW's existing LLM provider stack for each
test, evaluates the six check kinds, and writes a result JSON.

The same six check kinds are evaluated **identically** by TW's runner and
SMEEP's `smeep run` CLI. To keep them aligned without code duplication,
two options:

| Option | How | When to pick |
|---|---|---|
| **A. TW vendors check evaluation** | Port the ~50 lines of [smeep_runner/checks.py](../smeep_runner/checks.py) into TW. | Default. Simpler ops, no Python dep across repos. Tiny code; drift risk is small if both repos pin a shared test corpus. |
| **B. TW `pip install smeep`** | Import `smeep_runner.checks.evaluate`. | If the check evaluation grows non-trivial. |

Start with A. Both repos should share a **conformance test corpus**: a
set of `(reply, checks, expected_verdict)` triples committed to SMEEP
that both runners must pass. This catches drift.

### Provider stack

TW already supports Anthropic, OpenAI, Google, Ollama, plus BYOK via
OpenAI-compatible endpoints. Each maps to a `runtime.name` in the SMEEP
v2 result schema:

| TW provider | `runtime.name` | Notes |
|---|---|---|
| Ollama | `ollama` | `endpoint` populated. |
| Anthropic | `anthropic` | `endpoint` omitted (first-party). |
| OpenAI | `openai-compatible` | `endpoint: https://api.openai.com/v1`. |
| Google | `google` | `endpoint` omitted. |
| OpenAI-compatible BYOK (vLLM, Together, Groq, …) | `openai-compatible` | `endpoint` is the user-configured URL. |

### Tool-using tests (`mode: tools`)

SMEEP no longer has an OpenClaw-backed `mode: agent`. Tool tests use
`mode: tools`: the runner offers the model the plan's tools, runs each call
itself in a per-test sandbox, and feeds the result back (see
[PLANS.md](PLANS.md#how-mode-tools-works)). TW can implement them in two
phases:

- **Phase 1:** SKIP `mode: tools` tests.
- **Phase 2:** TW grows a native tool loop with the same tools and sandbox
  rules, and `mode: tools` tests run against it. This is bigger, separable
  work.

For first-PR scope, Phase 1.

### Streaming

The run-detail page renders progress per task. SSE shape:

```
event: task-start
data: {"test_id":"t1-ping"}

event: task-complete
data: {"test_id":"t1-ping","status":"PASS","duration_ms":1340,"reply_preview":"pong"}

event: run-complete
data: {"result_id":"...","summary":{...}}
```

## Storage

### TW local data dir

```
$TW_DATA/plans/
  drafts/<plan-id>.yaml            # user-authored, not yet promoted
  library-cache/<plan-id>.yaml     # cached copies of SMEEP plans
  library-index.json               # name, desc, hash, fetched_at
$TW_DATA/runs/
  <run-id>/result.json             # SMEEP-conformant result JSON
  <run-id>/log.txt                 # raw runner output
  <run-id>/manifest.json           # TW metadata: created_at, user, plan_id, model, status
```

Run IDs are UUIDs (same as `result.result_id`). Each run dir is
self-contained for archiving.

### Library distribution

Three sources for the public plan list:

| Source | Pros | Cons |
|---|---|---|
| **GitHub raw + index** | Zero infra. Fetch `https://raw.githubusercontent.com/agentstatelabs/SMEEP/main/plans/<id>.yaml` on demand; index via the contents API. | Unauth API rate limit (60/hr); use a token or cache. |
| **Git clone** | Robust, offline-tolerant. | Heavier disk; needs `git`. |
| **Local SMEEP checkout** (`SMEEP_HOME` env var) | Free; ideal for Claw installs that already ship SMEEP. | Only works when present. |

Recommended priority: **local checkout → git clone → GitHub raw**.

## API surface (TW backend)

Mirrors TW's existing `/templates` shape.

```
GET    /plans                      # list (library cache + drafts)
GET    /plans/library              # library only
GET    /plans/drafts               # drafts only
GET    /plans/{id}                 # detailed view (yaml + parsed + conformance check)
POST   /plans                      # create draft
PUT    /plans/{id}                 # update draft
DELETE /plans/{id}                 # delete draft (library plans read-only)
POST   /plans/library/refresh      # re-fetch library index
POST   /plans/{id}/run             # execute → run_id + SSE URL
GET    /runs                       # list runs
GET    /runs/{run_id}              # run status + result if complete
GET    /runs/{run_id}/stream       # SSE
POST   /runs/{run_id}/publish      # PR result to SMEEP (conformance-gated)
POST   /plans/{id}/promote         # PR draft to SMEEP library
```

## Open questions

1. **Conformance check strictness on publish.** A run with a model TW
   supports but SMEEP doesn't (yet) won't be publishable. Hard-block, or
   warn-and-allow? Lean **hard-block** — keeps the public archive clean,
   pushes the runtime addition through a SMEEP PR first.
2. **Extension fields on results.** Plans have `extensions:`; results
   don't. Do we need a `result.extensions.threadweaver:` for TW-only
   metadata (tab title, user-set labels)? Hold off until a use case
   appears — `submitter.notes` covers most needs.
3. **Auth + multi-user.** TW has user accounts. Drafts and runs should be
   per-user; library is shared. Published results record the user as
   submitter. Default plan-promotion permissions = "any authenticated
   user can open the PR; SMEEP maintainers approve."
4. **Publishing from TW without `gh`.** Recommended fallback: TW writes
   the file to a temp dir and opens a pre-filled GitHub URL.

## First TW PR proposal

A single small TW PR proving the round-trip:

1. Backend route listing plans from a local SMEEP checkout (configured
   via `SMEEP_HOME` env var, no auto-fetch yet).
2. `POST /plans/{id}/run` walks the plan natively (vendored check
   evaluation, TW's existing provider client), captures result JSON,
   stores under `$TW_DATA/runs/`.
3. Svelte `/plans` listing page + run-detail page rendering summary +
   per-task verdicts.
4. **Phase-1** tool-test handling: SKIP `mode: tools` tests.

Explicitly punted from the first PR: SSE streaming, draft authoring UI,
GitHub library fetch, publish flow, promote flow, native tool loop.
Each becomes a follow-up.

This proves the integration shape with minimum surface area, and is
testable end-to-end on a single dev box with both repos checked out.
