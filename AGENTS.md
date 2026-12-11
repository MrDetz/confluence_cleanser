# Confluence Cleanser: instructions for coding agents (pi-coder and similar)

This repository is the AI Lab's on-prem tool for cleansing Confluence Data Center pages. It runs on an
air-gapped host and calls a local Gemma 4 31B model through LiteLLM (vLLM backend).

## Operating the tool (most common agent task)

Use the `cleanser` CLI with `--json` and read the JSON. Full skill: `.agents/skills/confluence-cleanser/SKILL.md`.

Hard rules:
1. **A human chooses what to process.** Only select the spaces, page trees or pages the user named.
2. **Always dry-run first.** `select` then `plan`, then show the user the plan summary (`runs/<id>/plan.md`).
3. **Never pass `--yes` unless the user explicitly approved that exact write** (apply-tags, propose,
   sync-reviews, approve, reject, untag). Exit code 2 means "confirmation required": stop and ask.
4. **Never approve on behalf of a reviewer.** Approvals come from page owners / data stewards
   (`ai-approve` label on the proposal page, or the user telling you the named reviewer approved).
5. Never delete pages, never edit pages directly through the REST API, never remove labels other
   than through `cleanser untag`.
6. Do not send page content anywhere except the configured LiteLLM endpoint.

## Developing the tool

- Python 3.11+, package in `src/confluence_cleanser`. Install: `pip install -e .[dev]`.
- Tests: `pytest -q` (no network). End-to-end: `cleanser selftest`.
- The model never writes storage XHTML. It fills Pydantic schemas (`templates/schemas.py`); code renders
  pages (`templates/pages.py`). Tables, code, images, links and macros are frozen as tokens
  (`content/extract.py`) and restored byte-for-byte (`content/render.py`).
- Every transformation must pass `content/fidelity.py`. Do not loosen fidelity thresholds to make a
  page pass; fix the prompt or route the page to a human.
- Prompts live in `src/confluence_cleanser/prompts/*.md`. After changing one, run
  `cleanser eval --corpus synthetic_corpus` (and any local real-page corpus) and compare with the
  previous `metrics/eval-*.md`.
- Labels must never contain `:` (Confluence treats it as a namespace prefix).
- Keep dependencies minimal: the runtime host has no internet access.
