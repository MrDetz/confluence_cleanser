---
name: confluence-cleanser
description: Operate the AI Lab Confluence Cleanser CLI to tag tacit pages (meeting notes etc.) as ai-ingest-exclude, restructure How-To and Troubleshooting pages into standard templates with AI image descriptions, manage reviews, and report metrics. Use when the user asks to cleanse, tag, restructure, review or report on Confluence spaces or pages.
---

# Confluence Cleanser

All commands: `cleanser --json [--home DIR] <command> ...` (or `docker compose run --rm cleanser --json ...`).
Exit codes: 0 ok, 1 error, **2 = confirmation required (stop and ask the user)**.

## Standard flow

1. **Select** exactly what the user named:
   - `cleanser --json select --space OPS --tools tag,howto,troubleshoot,images`
   - `cleanser --json select --tree 123456` (page and descendants) or `--pages 1,2,3` or `--cql '...'`
   - Optional `--limit 25` for a pilot. Returns `run_id`.
2. **Plan (dry run, no Confluence writes):** `cleanser --json plan <run_id>`.
   Summarise for the user: counts by action/status, pages blocked by fidelity, pages needing a human,
   owners falling back to "AI Lab - Data Steward", sensitive images. Point them to
   `<home>/runs/<run_id>/plan.md` and `pages/<id>/proposed.md` previews.
3. **Only after the user approves each step:**
   - Tag tacit pages: `cleanser --json apply-tags <run_id> --yes` (label only, reversible with `untag`).
   - Create review pages: `cleanser --json propose <run_id> [--pages ...] --yes`.
4. **Reviews.** Reviewers edit the `[PROPOSED]` page and add `ai-approve` or `ai-reject[-reason]`.
   - List: `cleanser --json reviews`
   - Act on reviewer labels: `cleanser --json sync-reviews --yes` (needs user OK)
   - Direct decision relayed by the user: `cleanser --json approve <page_id> --reviewer "<name>" --yes`
     or `reject <page_id> --reason "<why>" --reviewer "<name>" --yes`
5. **Metrics:** `cleanser --json metrics` writes `<home>/metrics/metrics_summary.md` and CSVs.

## Other commands
- `cleanser --json check`: Confluence + model (text and vision) connectivity.
- `cleanser --json export --space KEY [--attachments]`: Markdown + YAML export store.
- `cleanser --json eval --corpus <dir> [--llm-only]`: score the model on a labelled corpus.
- `cleanser --json corpus-snapshot --name pilot1 --space KEY --limit 40`: local corpus for SME labelling.
- `cleanser --json runs` / `show <run_id>`.

## Never
- Pass `--yes` without explicit user approval for that specific write.
- Approve on a reviewer's behalf, or select spaces/pages the user did not name.
- Edit or delete Confluence pages by any other route.
