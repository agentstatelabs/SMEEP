# SMEEP Result Submission

<!--
This template is for submitting a benchmark result.
For plan changes, methodology, or bugfixes, use the default PR template instead.
-->

## What ran

- **Plan:** (e.g. `openclaw-tool-ladder` v1)
- **Model:** (e.g. `granite4.1:8b`, Q4_K_M)
- **Hardware fingerprint:** (e.g. `orin-nano-super-8gb-cuda12-6`)
- **Runtime:** (Ollama version)

The validation bot will fill in a full metadata table below. If that table
disagrees with what you typed above, something is wrong — fix the result
file (re-run `smeep run`) rather than editing the JSON by hand.

## Anything notable?

<!--
Optional context that helps reviewers. Examples:
  - thermal throttling at minute X
  - OLLAMA_KEEP_ALIVE setting and why
  - power cap / fan profile
  - first-time submitting on this hardware (so others know the fingerprint is real)
-->

## Checklist

- [ ] Result file produced by `smeep run`, not hand-edited
- [ ] Path is `results/<plan>/v<ver>/<hw>/<model>/<date>-<submitter>-<uuid8>.json`
- [ ] Plan is registered in `plans/` at the matching version
- [ ] Reviewed the auto-detected hardware fingerprint and confirmed it's appropriate

See [docs/PUBLISHING.md](../../docs/PUBLISHING.md) for the full flow.
