"""Archive copies. Confluence DC has no copy-page REST endpoint, so a copy is rebuilt:
create page from the storage body -> re-upload attachments -> copy labels -> verify -> restrict editing.

Layout inside each space:
  AI Archive
    [ARCHIVE] <ancestor 1>                (container mirroring the original tree)
      [ARCHIVE] <ancestor 2>
        [ARCHIVE 2026-12-10] <page title>  (the backup copy)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .. import logutil
from ..config import Settings
from ..confluence.models import ConfluenceError, Page
from ..content import storage as st
from ..content.render import macro, page_link

PROCESS_LABELS_ATTR = ("review_pending", "reviewed")


@dataclass
class ArchiveResult:
    archive_id: str
    archive_title: str
    attachments_copied: int
    restricted: bool
    warnings: list[str] = field(default_factory=list)


def _clip(title: str) -> str:
    return title if len(title) <= 255 else title[:252] + "..."


def _restrict(client, page_id: str, s: Settings, svc_user: str) -> bool:
    if not s.archive.restrict_edit:
        return False
    users = sorted({svc_user, *s.archive.restrict_edit_users})
    return client.set_edit_restriction(page_id, users, list(s.archive.restrict_edit_groups))


def _system_labels(s: Settings) -> list[str]:
    return [s.labels.archive, s.labels.exclude]


def ensure_root(client, space: str, s: Settings, svc_user: str) -> str:
    title = s.archive.root_title
    pid = client.find_page_by_title(space, title)
    if pid:
        return pid
    body = macro(
        "info",
        "<p>This page tree holds read-only backup copies of pages taken immediately before the AI Lab pipeline "
        "restructured them. The live pages stay in their original location. Archive pages are labelled "
        f"<code>{st.esc(s.labels.archive)}</code> and <code>{st.esc(s.labels.exclude)}</code> so AI tools ignore them.</p>"
        "<p>Do not edit these pages. Contact the AI Lab data stewards to restore content.</p>",
        {"title": "AI Lab archive"},
    )
    pid = client.create_page(space, title, body, None)
    client.add_labels(pid, _system_labels(s))
    _restrict(client, pid, s, svc_user)
    return pid


def _ensure_container(client, space: str, parent_id: str, original_id: str, original_title: str, s: Settings, svc_user: str) -> str:
    title = _clip(f"{s.archive.container_prefix} {original_title}")
    pid = client.find_page_by_title(space, title)
    if pid:
        return pid
    body = f"<p>Mirrors the location of {page_link(original_title)} (page ID {st.esc(original_id)}) in the original page tree.</p>"
    pid = client.create_page(space, title, body, parent_id)
    client.add_labels(pid, _system_labels(s))
    _restrict(client, pid, s, svc_user)
    return pid


def _unique_title(client, space: str, base: str, now: datetime) -> str:
    title = _clip(base)
    if not client.find_page_by_title(space, title):
        return title
    title = _clip(f"{base} ({now.strftime('%H%M%S')})")
    n = 2
    while client.find_page_by_title(space, title):
        title = _clip(f"{base} ({now.strftime('%H%M%S')}-{n})")
        n += 1
    return title


def archive_page(client, page: Page, s: Settings, now: datetime | None = None) -> ArchiveResult:
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    svc_user = (client.current_user() or {}).get("username", "")
    space = page.space_key
    parent = ensure_root(client, space, s, svc_user)
    for anc_id, anc_title in page.ancestors:
        if anc_title == s.archive.root_title:
            continue
        parent = _ensure_container(client, space, parent, anc_id, anc_title, s, svc_user)

    title = _unique_title(client, space, f"{s.archive.title_prefix.format(date=date)} {page.title}", now)
    header = macro(
        "info",
        f"<p>Archived copy of {page_link(page.title)} (page ID {st.esc(page.id)}, version {page.version}) "
        f"taken on {date} before AI Lab cleansing. Read-only backup - do not edit.</p>",
        {"title": "Archived original"},
    )
    archive_id = client.create_page(space, title, header + page.body, parent)
    warnings: list[str] = []

    # attachments
    copied = 0
    originals = client.list_attachments(page.id)
    for att in originals:
        try:
            data = client.download_attachment(att)
            client.upload_attachment(archive_id, att.title, data, att.media_type, comment=f"Archived from page {page.id}")
            copied += 1
        except ConfluenceError as exc:
            warnings.append(f"attachment {att.title} not copied: {exc}")

    # labels: keep the page's own labels, drop workflow labels, add archive + exclude
    process = {getattr(s.labels, a) for a in PROCESS_LABELS_ATTR}
    labels = [lb for lb in page.labels if lb not in process] + _system_labels(s)
    client.add_labels(archive_id, sorted(set(labels)))

    # verify before anyone touches the original
    copy = client.get_page(archive_id)
    copy_atts = {a.title for a in client.list_attachments(archive_id)}
    missing = {a.title for a in originals} - copy_atts
    if missing:
        raise ConfluenceError(f"archive verification failed: attachments missing {sorted(missing)}")
    if page.body.count("<ac:image") != copy.body.count("<ac:image") or not copy.body.strip():
        raise ConfluenceError("archive verification failed: body does not match original")

    restricted = _restrict(client, archive_id, s, svc_user)
    if s.archive.restrict_edit and not restricted:
        warnings.append("edit restriction could not be applied - see docs/PHASE0_VERIFICATION.md")
    logutil.info("archived", page_id=page.id, archive_id=archive_id, attachments=copied)
    return ArchiveResult(archive_id, title, copied, restricted, warnings)
