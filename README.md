# Confluence Cleanser (AI Lab, v0.1.0)

On-prem tools for cleansing Confluence Data Center 10.2 content so AI tools can use it safely. They are
driven by a local **Gemma 4 31B** model through **LiteLLM → vLLM**, with no internet access at runtime.

| Tool | Domain | What it does |
|---|---|---|
| **Tacit tagger** | all | Finds meeting minutes, status updates, brainstorms, personal notes and retros, then adds the `ai-ingest-exclude` label. It changes labels only and never touches content. |
| **How-To normalizer** | Operational Runbooks & Playbooks | Restructures procedures into the How-To template. |
| **Troubleshooting normalizer** | Domain & Product Knowledge | Restructures problem/fix pages into the Troubleshooting template. |
| **Image describer** | (with the two above) | Gemma 4 vision writes a marked "AI-generated image description" panel under each image, with secrets and personal data redacted. |
| **Metrics sidecar** | all | A local ledger of every tool run and model call, used to produce the value, usage and quality reports. |
| **Export store** | all | Markdown + YAML copy of each page, ready for migration (2029 end of support) and for whichever RAG stack is chosen later. |

## How it works

```
operator: select ──► plan (dry run) ──► apply-tags        (labels only)
                                   └──► propose ──► [PROPOSED] child page ──► reviewer edits + labels ai-approve / ai-reject
                                                                         └──► sync-reviews:
                                                                              archive copy (AI Archive tree, verified, read-only)
                                                                              → update original IN PLACE (same page ID, links intact)
                                                                              → labels → remove proposal → export
```

Safety design:
- **Humans choose** which spaces and pages to process. Nothing runs continuously.
- **Plan is a dry run.** Every Confluence write needs an explicit command with `--yes`.
- **The model never writes page markup.** It fills a fixed schema. Tables, code, images, links, Jira
  macros and other macros are frozen as tokens and restored byte-for-byte.
- **Fidelity checks on every page:** no dropped or invented elements; no commands, URLs or numbers that
  aren't in the source; error messages kept verbatim; checks on content coverage and on new words. A page that fails can't be proposed.
- **Archive before change:** the archive copy is checked (body and attachments) *before* the original is touched.
  If archiving fails, the original stays as it was.
- **Conflict detection:** if a page is edited after planning or during review, it won't be changed.
- Owners: an existing Owner property, or failing that the page creator, provided they're still active. Otherwise the owner is set to **AI Lab - Data Steward**.

## Quick start

```bash
# On a machine with internet access
docker build -t confluence-cleanser:0.1.0 .
docker save confluence-cleanser:0.1.0 | gzip > confluence-cleanser-0.1.0.tar.gz
# On the tools host (air-gapped)
docker load < confluence-cleanser-0.1.0.tar.gz
alias cleanser='docker compose -f docker-compose.example.yml run --rm cleanser'

cleanser selftest                    # offline end-to-end test (fake Confluence + stub model)
cleanser init                        # creates /data/config/settings.yaml and metrics/baselines.yaml
#   edit settings.yaml (Confluence URL, LiteLLM URL/model, stewards), export CONFLUENCE_PAT and LITELLM_API_KEY
cleanser check                       # Confluence + model (text and vision)
cleanser eval --corpus /app/synthetic_corpus      # measure Gemma on the synthetic golden set

cleanser select --space OPS --limit 25            # pilot
cleanser plan <run_id>                            # dry run; read runs/<run_id>/plan.md and pages/*/proposed.md
cleanser apply-tags <run_id> --yes
cleanser propose <run_id> --yes
cleanser sync-reviews --yes                       # after reviewers add ai-approve / ai-reject
cleanser metrics                                  # metrics/metrics_summary.md + CSVs
```

Without Docker: `pip install -e .[dev] && pytest -q && cleanser selftest`.

## Local folder layout (`$CLEANSER_HOME`, default `/data` in the container)

```
config/settings.yaml          settings (no secrets)
state/cleanser.db             SQLite: content hashes, page state, every tool event and LLM call
runs/<run-id>/                selection.json, plan.md/csv/json, run_report.md
  pages/<page-id>/            source.storage.xml, view.md, classification.json, llm_output.json,
                              fidelity.json, images.json, proposed.storage.xml, proposed.md
metrics/                      baselines.yaml, metrics_summary.md, metrics.json, *.csv, eval-*.md/csv
export/<SPACE>/<tree>/        <id>-<slug>.md (+ .storage.xml), _attachments/
logs/cleanser.log.jsonl       structured log
corpus/<name>/                local evaluation corpora (real pages never leave the host)
```

## Documentation
- `docs/LABELS_AND_PROPERTIES.md`: labels, page properties and templates
- `docs/METRICS.md`: every metric and how value is calculated
- `docs/PHASE0_VERIFICATION.md`: what to verify on your real Confluence 10.2.20 and LiteLLM/vLLM before the pilot
- `docs/MIGRATION_AND_RAG.md`: how the export store supports the 2029 migration and a future RAG stack
- `docs/SME_PATTERN_REQUEST.md`: what to ask SMEs for, so the synthetic corpus can be improved
- `confluence_templates/`: How-To and Troubleshooting page templates for people writing *new* pages
- `AGENTS.md` and `.agents/skills/confluence-cleanser/SKILL.md`: pi-coder integration
