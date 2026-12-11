"""Canonical export store: one Markdown file per page with YAML front matter, mirroring the page tree.

Purpose: (1) a migration-ready copy for the 2029 Confluence DC end of support (Confluence Cloud or a
self-hosted wiki), and (2) a stable ingestion source for whichever RAG stack is chosen, independent
of the wiki product. `ai_ingest: false` in the front matter carries the ai-ingest-exclude decision.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

from ..config import Settings
from ..content import storage as st
from ..content.extract import extract, to_markdown
from ..logutil import now_iso
from ..metrics.ledger import Ledger
from ..paths import DataPaths


def slug(s: str, n: int = 60) -> str:
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "-", s)[:n].strip("-") or "page"


def export_page(client, page_id: str, s: Settings, paths: DataPaths, ledger: Ledger | None = None,
                attachments: bool = False) -> Path:
    page = client.get_page(page_id)
    ex = extract(page.body, (s.review.notes_title,), s.images.panel_title)
    tree = [slug(t) for _, t in page.ancestors]
    folder = paths.export_dir / page.space_key / Path(*tree) if tree else paths.export_dir / page.space_key
    folder.mkdir(parents=True, exist_ok=True)
    md_path = folder / f"{page.id}-{slug(page.title)}.md"
    att_dir = paths.export_dir / page.space_key / "_attachments" / page.id
    rel = os.path.relpath(att_dir, folder).replace(os.sep, "/")

    state = (ledger.page(page_id) if ledger else None) or {}
    labels = sorted(page.labels)
    front = {
        "id": page.id,
        "title": page.title,
        "space": page.space_key,
        "path": [t for _, t in page.ancestors],
        "parent_id": page.parent_id,
        "url": page.url,
        "version": page.version,
        "last_modified": page.last_modified,
        "labels": labels,
        "properties": {p.key: p.value_text for p in ex.properties},
        "ai_ingest": s.labels.exclude not in labels and s.labels.archive not in labels,
        "content_type": state.get("content_type"),
        "domain": state.get("domain"),
        "cleansed_at": state.get("cleansed_at"),
        "archive_page_id": state.get("archive_page_id"),
        "content_hash": st.content_hash(page.body),
        "exported_at": now_iso(),
    }
    body_md = to_markdown(ex, attachments_rel=rel, jira_base_url=s.confluence.jira_base_url)
    md_path.write_text("---\n" + yaml.safe_dump(front, sort_keys=False, allow_unicode=True) + "---\n\n" + f"# {page.title}\n\n" + body_md,
                       encoding="utf-8")
    # keep the original storage body next to the Markdown for lossless re-import
    md_path.with_suffix(".storage.xml").write_text(page.body, encoding="utf-8")
    if attachments:
        atts = client.list_attachments(page.id)
        if atts:
            att_dir.mkdir(parents=True, exist_ok=True)
            for a in atts:
                (att_dir / a.title).write_bytes(client.download_attachment(a))
    if ledger:
        ledger.event(None, page.id, "export", "exported", "success", space_key=page.space_key, path=str(md_path))
    return md_path


def export_space(client, space: str, s: Settings, paths: DataPaths, ledger: Ledger | None, attachments: bool = False,
                 include_archive: bool = False) -> list[Path]:
    out = []
    for pid in client.space_page_ids(space):
        page = client.get_page(pid)
        if not include_archive and (s.labels.archive in page.labels or page.title.startswith(s.review.proposed_prefix)):
            continue
        out.append(export_page(client, pid, s, paths, ledger, attachments))
    return out
