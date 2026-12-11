# Migration (2029) and RAG readiness

Confluence Data Center reaches end of support in 2029. The target may be Confluence Cloud or a self-hosted wiki.
The cleanser prepares for either in three ways.

## 1. Portable page structure
Cleansed pages use only portable building blocks: headings, lists, tables, code blocks, info/warning/note panels,
and a single Page Properties table. These convert cleanly to Confluence Cloud (through the Atlassian migration tools)
and to Markdown-based wikis. The page ID is recorded as a property, so links can be remapped after migration.

## 2. Canonical export store (`export/`)
`cleanser export --space KEY --attachments` writes, for each page:
- `<tree>/<id>-<slug>.md`: Markdown with YAML front matter: id, title, space, path, parent_id,
  labels, every page property, `ai_ingest` (false when the page is excluded or archived), content type,
  domain, cleansing date, archive page ID, content hash
- `<tree>/<id>-<slug>.storage.xml`: the exact Confluence storage body, for lossless re-import
- `_attachments/<id>/`: attachment files

Page links become `[[Page Title]]`, user mentions become `@username`, and Jira keys become links when
`confluence.jira_base_url` is set. Approved pages are exported automatically. Whole spaces can be
exported at any time. Keep this folder in an on-prem Git repository to get history and diffs.

Mapping to a future wiki: labels → tags, Page Properties → page metadata, folder tree → page tree,
`.storage.xml` → re-import into Confluence Cloud if that's the target.

**Archive tree decision for 2029:** archive copies double the page count for every cleansed page. Consider exporting
them to cold storage (`export --include-archive`) rather than migrating them.

## 3. RAG independence
Whichever RAG stack you choose can read either Confluence (filter: `label != "ai-ingest-exclude"`) or the export
store (filter: `ai_ingest: true`). The export store is the better source: it's stable across a wiki migration,
already chunked by fixed H2 sections, carries metadata for filtering (domain, content type, product, owner),
and includes the AI image descriptions as text.
