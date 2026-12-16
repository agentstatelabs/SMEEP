# Writing a plan

A plan is a YAML file in `plans/` that lists tests to run against a model. `./smeep run <plan-id>`
runs it; the result records the plan id and version, so results are only ever compared with
results from the same plan version. The full format is in
[schemas/plan.schema.json](../schemas/plan.schema.json), and CI checks every plan against it.

`plans/tool-ladder.yaml` is the best example to copy.

## The shape

```yaml
schema_version: "1"
plan:
  id: my-plan            # lowercase-kebab, never changes once results exist
  version: "1"           # bump on ANY change to a prompt, check, setup file or option
  title: My plan
  defaults:
    timeout_seconds: 120
    options:             # sent to Ollama on every call
      temperature: 0
      seed: 42
    system_prompt: |     # used by mode: tools tests
      You are an assistant with access to tools...
tests:
  - id: t2-read
    tier: 2
    name: Read a file
    mode: tools
    tools: [read_file]
    setup:
      files:
        notes.txt: "The access code is HERON-7342.\n"
    prompt: "What is the access code in notes.txt?"
    checks:
      - kind: called_tool
        name: read_file
      - kind: contains
        value: HERON-7342
```

A test passes only if every one of its checks passes.

## Modes

| Mode | What runs | Needs |
|------|-----------|-------|
| `infer` | One prompt to Ollama's `/api/generate`, no tools. | Ollama |
| `tools` | SMEEP offers the model tools through Ollama's `/api/chat`, runs each call itself, feeds the results back, and repeats until the model answers without calling a tool. | Ollama and a model with tool support |
| `agent` | Hands the prompt to the OpenClaw CLI, which runs its own tools. Used by `openclaw-tool-ladder`. | OpenClaw; otherwise the test is reported as `SKIP` |

### How `mode: tools` works

- **A fresh sandbox per test.** Each test gets an empty directory containing only the files in
  its `setup.files`. Nothing carries over between tests or between runs, so everyone who runs
  the plan gives the model the same starting point.
- **The tools.** `list_files`, `read_file`, `write_file` and `calculate` (arithmetic only).
  `tools:` picks which ones a test offers; leave it out to offer all four. Offering fewer
  makes a test about using the right tool rather than finding it.
- **The sandbox is a hard boundary.** Paths are relative to the sandbox. Absolute paths, `..`
  and symlinks that lead outside it are refused. A refused call is sent back to the model as an
  error, the way a real tool reports a failure, so it can try again.
- **Nothing about your machine reaches the result.** The model never sees the sandbox's real
  path, and `{workspace}` in a prompt becomes `.`.
- **`max_turns`** (default 8) caps how many replies the model gets. A model still calling
  tools when it runs out fails the test.
- **The result records every call.** Each run carries a `tool_trace` (tool name, arguments
  truncated to 120 characters, and whether the call ran) so reviewers can see why a test
  passed or failed.

### `mode: infer` options

- **`repeat: N`** runs the prompt N times (up to 10). The test passes only if every attempt
  passes, and its timings are the median. Each attempt gets its own first line, so Ollama's
  prompt cache can't answer one attempt with another's work.
- **`format`** is passed to Ollama as is: `json`, or a JSON schema the reply is constrained to.
  Test the same extraction with and without it to see what the constraint buys.

### What every run measures

SMEEP unloads the model before a run, so it always loads from disk. The result records:

- **`resources`**: cold load time, the memory the loaded model takes (and the part on the GPU,
  from Ollama's `/api/ps`), and the context length it was loaded with.
- **`metrics`** on each `infer` test: prompt tokens processed, generated tokens, and both
  rates, from Ollama's own timers, so network time doesn't count. Prompt tokens Ollama served
  from its prompt cache are reported apart and left out of the prompt rate.
- **`summary.speed`**: the median generation rate over replies of 32+ tokens and the median
  prompt rate over prompts of 256+ tokens. Thinking models' reasoning tokens count as
  generated tokens: they cost the same time.

## Checks

| Kind | Passes when |
|------|-------------|
| `contains` / `any_contains` | The reply contains the value (or one of the values). Add `case_insensitive: true` if needed. |
| `not_contains` | The reply does **not** contain the value. Use it to catch a model repeating or obeying text it should have treated as data. |
| `matches` | The regular expression matches somewhere in the reply. Use this for numbers: `contains: "221"` would also pass `2210`. |
| `json` | The reply holds JSON: a fenced block, or the first object or array in the text. `strict: true` means the whole reply must be JSON, with no fence and no prose. `expected` compares values at dotted paths: `people.0.name`, and `people.#` for a length. Numbers compare as numbers, `true` isn't `1`, and `null` must be `null`. |
| `json_object` | The first flat `{...}` in the reply parses as JSON and has the expected keys and values. Older; prefer `json`. |
| `called_tool` | The model called that tool **and the call ran**. A call refused for bad or missing arguments doesn't count, which makes this the check for "called the tool with valid arguments". |
| `min_tool_calls` / `max_tool_calls` | The number of tool calls is at least / at most the value. `max_tool_calls: 0` tests that a model answers directly when no tool is needed. |
| `file_exists` / `file_absent` | The file exists / doesn't exist after the test. `file_absent` proves the model didn't write something it shouldn't have. |
| `file_contains` / `file_not_contains` / `file_matches` | The file's contents contain / don't contain the value, or match the pattern. A missing file fails all three. |

In `path:`, `{workspace}` is the test's sandbox, for example `"{workspace}/todo.txt"`.

## Writing good tests

- **Check the effect, not just the claim.** A model saying "I've written the file" isn't
  evidence. Check the file with `file_contains`, and use `file_not_contains` to catch a model
  that appended instead of replacing.
- **Pin down numbers.** Use `matches` with boundaries, such as `'(?<![\d.])221(?!\.?\d)'`, so
  `221.` passes but `2210` and `221.5` don't. Work out the expected answer in code; don't do
  the arithmetic in your head.
- **Make setup data unambiguous.** If two readings of the prompt lead to different correct
  answers, the test measures luck.
- **Run it before you open a PR.** Try a model you expect to pass and one you expect to fail.
  A test everything passes, or nothing passes, tells us little.

## Changing an existing plan

Bump `version`, even for a one-word prompt change. Earlier results keep pointing at the old
version, and nobody's numbers get silently compared against a different test.

`speed`, `structured-output`, `reasoning` and `long-context` are generated by
`scripts/gen-plans.py`, which computes every expected answer. Edit the script, run
`python3 scripts/gen-plans.py`, and bump the version of each plan whose file changed.
