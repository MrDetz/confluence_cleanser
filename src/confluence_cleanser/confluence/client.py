"""Confluence Data Center REST client (REST API v1, which DC 10.x still serves).

Only the calls the cleanser needs. Notes:
* DC has no "copy page" REST endpoint (Atlassian KB / CONFSERVER-60397), so archive copies are
  rebuilt from the storage body + attachment re-upload (see workflow/archive.py).
* The restriction endpoint differs between DC versions; `set_edit_restriction` tries the known
  variants and returns False if none works, so the operator can see it in the run report.
"""
from __future__ import annotations

import time
from typing import Iterator
from urllib.parse import quote

import requests

from .. import logutil
from .models import Attachment, ConfluenceError, Page

EXPAND_PAGE = "body.storage,version,space,ancestors,metadata.labels,history"


class ConfluenceClient:
    def __init__(self, base_url: str, token: str, verify_tls: bool | str = True, timeout_s: int = 60, page_size: int = 50):
        if not base_url:
            raise ConfluenceError("confluence.base_url is not configured")
        if not token:
            raise ConfluenceError("Confluence personal access token is empty (check confluence.token_env)")
        self.base = base_url.rstrip("/")
        self.timeout = timeout_s
        self.page_size = page_size
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})
        self.s.verify = verify_tls
        self._me: dict | None = None

    # ------------------------------------------------------------------ http
    def _req(self, method: str, path: str, *, params=None, json=None, files=None, headers=None, raw=False, ok=(200, 201, 204)):
        url = path if path.startswith("http") else f"{self.base}{path}"
        last_exc = None
        for attempt in range(4):
            try:
                r = self.s.request(method, url, params=params, json=json, files=files, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:  # network hiccup
                last_exc = exc
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                wait = int(r.headers.get("Retry-After", 2 ** attempt))
                logutil.warn("confluence retry", status=r.status_code, path=path, wait=wait)
                time.sleep(wait)
                last_exc = ConfluenceError(f"{method} {path} -> {r.status_code}", r.status_code)
                continue
            if r.status_code not in ok:
                raise ConfluenceError(f"{method} {path} -> {r.status_code}: {r.text[:500]}", r.status_code)
            if raw:
                return r
            return r.json() if r.content and "json" in r.headers.get("Content-Type", "") else None
        raise ConfluenceError(f"{method} {path} failed after retries: {last_exc}")

    def _paged(self, path: str, params: dict) -> Iterator[dict]:
        start = 0
        while True:
            p = dict(params, start=start, limit=self.page_size)
            data = self._req("GET", path, params=p)
            results = data.get("results", [])
            yield from results
            if not data.get("_links", {}).get("next") or not results:
                return
            start += len(results)

    # ------------------------------------------------------------------ identity / health
    def current_user(self) -> dict:
        if self._me is None:
            self._me = self._req("GET", "/rest/api/user/current")
        return self._me

    def get_user(self, username: str | None = None, key: str | None = None) -> dict | None:
        params = {"username": username} if username else {"key": key}
        try:
            return self._req("GET", "/rest/api/user", params=params)
        except ConfluenceError as exc:
            if exc.status in (404, 400):
                return None
            raise

    def list_active_usernames(self) -> set[str]:
        """Admin-only endpoint (present in DC 10 REST docs). Returns usernames of active users."""
        names: set[str] = set()
        for u in self._paged("/rest/api/admin/users/list/active", {}):
            if isinstance(u, dict) and u.get("username"):
                names.add(u["username"])
            elif isinstance(u, str):
                names.add(u)
        return names

    # ------------------------------------------------------------------ pages
    def _to_page(self, d: dict) -> Page:
        hist = d.get("history") or {}
        created_by = hist.get("createdBy") or {}
        version = d.get("version") or {}
        return Page(
            id=str(d["id"]),
            title=d["title"],
            space_key=(d.get("space") or {}).get("key", ""),
            version=int(version.get("number", 1)),
            body=((d.get("body") or {}).get("storage") or {}).get("value", ""),
            labels=[lb["name"] for lb in ((d.get("metadata") or {}).get("labels") or {}).get("results", [])],
            ancestors=[(str(a["id"]), a["title"]) for a in d.get("ancestors", [])],
            creator_username=created_by.get("username"),
            creator_userkey=created_by.get("userKey"),
            last_modified=version.get("when"),
            last_modifier=(version.get("by") or {}).get("username"),
            url=self.base + (d.get("_links") or {}).get("webui", f"/pages/viewpage.action?pageId={d['id']}"),
        )

    def get_page(self, page_id: str) -> Page:
        return self._to_page(self._req("GET", f"/rest/api/content/{page_id}", params={"expand": EXPAND_PAGE}))

    def find_page_by_title(self, space_key: str, title: str) -> str | None:
        data = self._req("GET", "/rest/api/content", params={"spaceKey": space_key, "title": title, "type": "page"})
        res = data.get("results", [])
        return str(res[0]["id"]) if res else None

    def cql_page_ids(self, cql: str) -> list[str]:
        return [str(r["id"]) for r in self._paged("/rest/api/content/search", {"cql": cql})]

    def space_page_ids(self, space_key: str) -> list[str]:
        return self.cql_page_ids(f'space = "{space_key}" and type = page')

    def descendant_ids(self, page_id: str) -> list[str]:
        return [str(r["id"]) for r in self._paged(f"/rest/api/content/{page_id}/descendant/page", {})]

    def create_page(self, space_key: str, title: str, body: str, parent_id: str | None = None) -> str:
        payload = {
            "type": "page",
            "title": title,
            "space": {"key": space_key},
            "body": {"storage": {"value": body, "representation": "storage"}},
        }
        if parent_id:
            payload["ancestors"] = [{"id": parent_id}]
        return str(self._req("POST", "/rest/api/content", json=payload)["id"])

    def update_page(self, page_id: str, title: str, body: str, current_version: int, message: str = "") -> int:
        payload = {
            "id": page_id,
            "type": "page",
            "title": title,
            "body": {"storage": {"value": body, "representation": "storage"}},
            "version": {"number": current_version + 1, "message": message[:250], "minorEdit": False},
        }
        data = self._req("PUT", f"/rest/api/content/{page_id}", json=payload)
        return int(data["version"]["number"])

    def delete_page(self, page_id: str) -> None:
        """Moves the page to the space trash (recoverable by a space admin)."""
        self._req("DELETE", f"/rest/api/content/{page_id}")

    # ------------------------------------------------------------------ labels
    def add_labels(self, page_id: str, labels: list[str]) -> None:
        if labels:
            self._req("POST", f"/rest/api/content/{page_id}/label", json=[{"prefix": "global", "name": lb} for lb in labels])

    def remove_label(self, page_id: str, label: str) -> None:
        try:
            self._req("DELETE", f"/rest/api/content/{page_id}/label", params={"name": label})
        except ConfluenceError as exc:
            if exc.status != 404:
                raise

    # ------------------------------------------------------------------ attachments
    def list_attachments(self, page_id: str) -> list[Attachment]:
        out = []
        for a in self._paged(f"/rest/api/content/{page_id}/child/attachment", {"expand": "version"}):
            ext = a.get("extensions") or {}
            out.append(
                Attachment(
                    id=str(a["id"]),
                    title=a["title"],
                    media_type=ext.get("mediaType", "application/octet-stream"),
                    size=int(ext.get("fileSize", 0) or 0),
                    download_path=(a.get("_links") or {}).get("download", ""),
                )
            )
        return out

    def download_attachment(self, att: Attachment) -> bytes:
        r = self._req("GET", att.download_path, raw=True)
        return r.content

    def upload_attachment(self, page_id: str, filename: str, data: bytes, media_type: str, comment: str = "") -> None:
        files = {"file": (filename, data, media_type)}
        form_comment = {"comment": (None, comment)} if comment else {}
        self._req(
            "POST",
            f"/rest/api/content/{page_id}/child/attachment",
            files={**files, **form_comment},
            headers={"X-Atlassian-Token": "nocheck"},
        )

    # ------------------------------------------------------------------ restrictions
    def set_edit_restriction(self, page_id: str, usernames: list[str], groups: list[str]) -> bool:
        """Restrict editing to the given users/groups. Returns False if this DC version rejects every variant.

        VERIFY IN PHASE 0 against DC 10.2.20 - see docs/PHASE0_VERIFICATION.md.
        """
        restriction = {
            "operation": "update",
            "restrictions": {
                "user": [{"type": "known", "username": u} for u in usernames],
                "group": [{"type": "group", "name": g} for g in groups],
            },
        }
        attempts = [
            ("PUT", f"/rest/experimental/content/{page_id}/restriction", [restriction]),
            ("PUT", f"/rest/api/content/{page_id}/restriction", [restriction]),
            ("POST", f"/rest/api/content/{page_id}/restriction", [restriction]),
        ]
        for method, path, body in attempts:
            try:
                self._req(method, path, json=body)
                return True
            except ConfluenceError as exc:
                if exc.status in (404, 405, 400, 501):
                    continue
                raise
        logutil.warn("edit restriction not applied (no supported endpoint)", page_id=page_id)
        return False

    @staticmethod
    def quote_title(title: str) -> str:
        return quote(title)
