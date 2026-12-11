"""In-memory stand-in for Confluence DC. Used by tests, `cleanser selftest`, and offline demos.

It enforces the behaviours that matter for the cleanser: unique titles per space, version
numbers, labels, attachments, parent/child trees, and edit restrictions.
"""
from __future__ import annotations

import itertools
import mimetypes
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .models import Attachment, ConfluenceError, Page


@dataclass
class _FakePage:
    id: str
    space_key: str
    title: str
    body: str
    parent_id: str | None
    version: int = 1
    labels: list[str] = field(default_factory=list)
    attachments: dict[str, tuple[bytes, str]] = field(default_factory=dict)  # name -> (data, media type)
    creator: str = "jdoe"
    restricted_editors: tuple[list[str], list[str]] | None = None
    trashed: bool = False
    history: list[str] = field(default_factory=list)  # previous bodies


class FakeConfluence:
    def __init__(self, service_user: str = "svc-cleanser", restriction_supported: bool = True):
        self.pages: dict[str, _FakePage] = {}
        self._ids = itertools.count(900001)
        self.service_user = service_user
        self.restriction_supported = restriction_supported
        self.users = {service_user: {"username": service_user, "userKey": f"key-{service_user}", "displayName": "Cleanser Service"}}
        self.active_usernames: set[str] = {service_user}
        self.calls: list[tuple[str, str]] = []  # (operation, page id) audit for tests

    # ------------------------------------------------------------- loading
    @classmethod
    def from_corpus(cls, corpus_dir: Path) -> "FakeConfluence":
        """Load <corpus>/<SPACE>/<slug>/{page.xml, meta.yaml, attachments/*}."""
        fc = cls()
        pending: list[tuple[str, dict, Path]] = []
        for meta_file in sorted(Path(corpus_dir).glob("*/*/meta.yaml")):
            meta = yaml.safe_load(meta_file.read_text(encoding="utf-8"))
            pending.append((meta_file.parent.parent.name, meta, meta_file.parent))
        slug_to_id: dict[str, str] = {}
        for space, meta, folder in pending:
            slug_to_id[folder.name] = str(meta["id"])
        for space, meta, folder in pending:
            pid = str(meta["id"])
            parent = meta.get("parent")
            page = _FakePage(
                id=pid,
                space_key=space,
                title=meta["title"],
                body=(folder / "page.xml").read_text(encoding="utf-8"),
                parent_id=slug_to_id.get(parent) if parent else None,
                labels=list(meta.get("labels", [])),
                creator=meta.get("creator", "jdoe"),
            )
            att_dir = folder / "attachments"
            if att_dir.exists():
                for f in sorted(att_dir.iterdir()):
                    mt = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                    page.attachments[f.name] = (f.read_bytes(), mt)
            fc.pages[pid] = page
            creator = page.creator
            fc.users.setdefault(creator, {"username": creator, "userKey": f"key-{creator}", "displayName": creator})
            if meta.get("creator_active", True):
                fc.active_usernames.add(creator)
        return fc

    # ------------------------------------------------------------- helpers
    def _get(self, page_id: str) -> _FakePage:
        p = self.pages.get(str(page_id))
        if not p or p.trashed:
            raise ConfluenceError(f"page {page_id} not found", 404)
        return p

    def _ancestors(self, p: _FakePage) -> list[tuple[str, str]]:
        chain = []
        cur = p.parent_id
        while cur:
            a = self.pages[cur]
            chain.append((a.id, a.title))
            cur = a.parent_id
        return list(reversed(chain))

    def _check_title(self, space: str, title: str, exclude_id: str | None = None) -> None:
        if len(title) > 255:
            raise ConfluenceError("title too long", 400)
        for p in self.pages.values():
            if p.space_key == space and p.title == title and not p.trashed and p.id != exclude_id:
                raise ConfluenceError(f"A page with this title already exists: {title}", 400)

    # ------------------------------------------------------------- API surface (mirrors ConfluenceClient)
    def current_user(self) -> dict:
        return self.users[self.service_user]

    def get_user(self, username: str | None = None, key: str | None = None) -> dict | None:
        if username:
            return self.users.get(username)
        for u in self.users.values():
            if u["userKey"] == key:
                return u
        return None

    def list_active_usernames(self) -> set[str]:
        return set(self.active_usernames)

    def get_page(self, page_id: str) -> Page:
        p = self._get(page_id)
        return Page(
            id=p.id,
            title=p.title,
            space_key=p.space_key,
            version=p.version,
            body=p.body,
            labels=list(p.labels),
            ancestors=self._ancestors(p),
            creator_username=p.creator,
            creator_userkey=f"key-{p.creator}",
            url=f"https://wiki.fake/pages/viewpage.action?pageId={p.id}",
        )

    def find_page_by_title(self, space_key: str, title: str) -> str | None:
        for p in self.pages.values():
            if p.space_key == space_key and p.title == title and not p.trashed:
                return p.id
        return None

    def cql_page_ids(self, cql: str) -> list[str]:
        # Minimal support: space = "X" [and label = "y"]
        import re

        space = re.search(r'space\s*=\s*"?([A-Za-z0-9_~-]+)"?', cql)
        label = re.search(r'label\s*=\s*"?([A-Za-z0-9_:-]+)"?', cql)
        out = []
        for p in self.pages.values():
            if p.trashed:
                continue
            if space and p.space_key != space.group(1):
                continue
            if label and label.group(1) not in p.labels:
                continue
            out.append(p.id)
        return out

    def space_page_ids(self, space_key: str) -> list[str]:
        return [p.id for p in self.pages.values() if p.space_key == space_key and not p.trashed]

    def descendant_ids(self, page_id: str) -> list[str]:
        out = []
        frontier = [str(page_id)]
        while frontier:
            cur = frontier.pop()
            kids = [p.id for p in self.pages.values() if p.parent_id == cur and not p.trashed]
            out.extend(kids)
            frontier.extend(kids)
        return out

    def create_page(self, space_key: str, title: str, body: str, parent_id: str | None = None) -> str:
        self._check_title(space_key, title)
        pid = str(next(self._ids))
        self.pages[pid] = _FakePage(id=pid, space_key=space_key, title=title, body=body, parent_id=parent_id, creator=self.service_user)
        self.calls.append(("create", pid))
        return pid

    def update_page(self, page_id: str, title: str, body: str, current_version: int, message: str = "") -> int:
        p = self._get(page_id)
        if current_version != p.version:
            raise ConfluenceError("version conflict", 409)
        self._check_title(p.space_key, title, exclude_id=p.id)
        if p.restricted_editors is not None:
            users, _groups = p.restricted_editors
            if self.service_user not in users:
                raise ConfluenceError("not permitted", 403)
        p.history.append(p.body)
        p.title, p.body = title, body
        p.version += 1
        self.calls.append(("update", p.id))
        return p.version

    def delete_page(self, page_id: str) -> None:
        self._get(page_id).trashed = True
        self.calls.append(("delete", str(page_id)))

    def add_labels(self, page_id: str, labels: list[str]) -> None:
        p = self._get(page_id)
        for lb in labels:
            if ":" in lb:
                raise ConfluenceError(f"invalid label {lb}", 400)
            if lb not in p.labels:
                p.labels.append(lb)
        self.calls.append(("label", p.id))

    def remove_label(self, page_id: str, label: str) -> None:
        p = self._get(page_id)
        if label in p.labels:
            p.labels.remove(label)

    def list_attachments(self, page_id: str) -> list[Attachment]:
        p = self._get(page_id)
        return [
            Attachment(id=f"att-{p.id}-{i}", title=name, media_type=mt, size=len(data), download_path=f"{p.id}/{name}")
            for i, (name, (data, mt)) in enumerate(p.attachments.items())
        ]

    def download_attachment(self, att: Attachment) -> bytes:
        pid, name = att.download_path.split("/", 1)
        return self._get(pid).attachments[name][0]

    def upload_attachment(self, page_id: str, filename: str, data: bytes, media_type: str, comment: str = "") -> None:
        self._get(page_id).attachments[filename] = (data, media_type)

    def set_edit_restriction(self, page_id: str, usernames: list[str], groups: list[str]) -> bool:
        if not self.restriction_supported:
            return False
        self._get(page_id).restricted_editors = (list(usernames), list(groups))
        return True
