# Labels, page properties and templates

## Labels (all configurable in settings.yaml)

Confluence treats `:` in a label as a namespace prefix, so every label here uses hyphens.

| Label | Applied to | When |
|---|---|---|
| `ai-ingest-exclude` | tacit pages; every archive copy; every `[PROPOSED]` page | `apply-tags`, archiving, `propose` |
| `kb-howto` | live page | on approval of a How-To restructure |
| `kb-troubleshoot` | live page | on approval of a Troubleshooting restructure |
| `ai-image-described` | live page | on approval, if AI image descriptions were added |
| `ai-generated` | pages created entirely by AI | reserved: no v0.1 tool creates such pages yet |
| `ai-archive` | archive copies and archive tree pages | archiving |
| `ai-review-pending` | live page and its `[PROPOSED]` page | `propose`; removed on approve/reject |
| `ai-reviewed` | live page | on approval |
| `ai-approve` / `ai-reject[-reason]` | `[PROPOSED]` page | **added by reviewers** to signal their decision |

`ai-altered` is not used anywhere (per your decision). Existing labels are never removed. They are copied to archive copies,
except the workflow labels `ai-review-pending` and `ai-reviewed`.

Reject reasons a reviewer can add: `ai-reject-content-loss`, `ai-reject-invented-content`,
`ai-reject-wrong-type`, `ai-reject-formatting`, `ai-reject-other`. They feed the quality metrics.

## Page Properties (top of every cleansed page)

| Property | Source |
|---|---|
| Content type | How-To / Troubleshooting |
| Domain | one of the five areas |
| Product / System, Applies to | extracted by the model from the page (left blank if absent) |
| Error messages | Troubleshooting only: short form of each error |
| Owner | existing Owner property → page creator (if active) → **AI Lab - Data Steward** |
| Last validated | kept from the page if present, otherwise "Not yet validated" |
| Review cycle | from settings (default 12 months) |
| Related Jira | issue keys found on the page |
| Source page ID | page ID (stable across renames and migrations) |
| AI status | states that a person wrote the content, the pipeline restructured it and a reviewer approved it |
| Cleansed | date · pipeline version · link to the archived original |
| Cleansing ID | `<run-id>/<source hash>`, which links back to the local ledger and run folder |

Any other existing page properties are kept, in their original order, after these rows.

**Page Properties Report gotcha:** archive copies carry the original labels. To keep Page Properties Report macros
from listing archive copies, add `and label != "ai-archive"` to their label/CQL filter.

## Template section order

**How-To:** Summary → (warning panel) → Before you start → Steps (numbered: action, details, *Expected
result*) → Verify → Roll back → Related → Additional notes.

**Troubleshooting:** Summary → Symptoms → Error messages (verbatim, in code blocks) → Cause → Resolution
(numbered) → Workaround (if any) → Escalation → Related → Additional notes.

Required sections with no source content show a **"MISSING - owner to supply"** note rather than
invented text. These are counted as *knowledge gaps identified* in the metrics.

*Additional notes* holds source content the model couldn't place anywhere else, so nothing is dropped.

## Why this suits both people and AI
- Fixed H2 headings in a fixed order mean retrieval can split pages by section and keep each piece meaningful.
- Metadata sits in one predictable table, which becomes YAML front matter on export.
- One action per step, with expected results, gives answers that work well for both people and models.
- Only portable building blocks are used (headings, lists, tables, code blocks, panels), so pages migrate cleanly.
