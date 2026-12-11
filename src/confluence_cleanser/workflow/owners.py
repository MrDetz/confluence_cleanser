"""Owner resolution: existing 'Owner' page property -> page creator -> fallback 'AI Lab - Data Steward'."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..confluence.models import Page
from ..content import storage as st
from ..content.extract import ExtractedPage
from ..content.render import user_mention


@dataclass
class OwnerInfo:
    xml: str  # value for the Owner page property
    text: str  # plain-text name for reports
    username: str | None
    userkey: str | None
    is_fallback: bool
    reason: str


class ActiveUsers:
    """Decides whether a user is still active. Sources, in order: a file, the admin API, a user lookup."""

    def __init__(self, client, s: Settings):
        self.client = client
        self.s = s
        self._set: set[str] | None = None
        if s.owners.active_users_file and Path(s.owners.active_users_file).exists():
            self._set = {ln.strip().lower() for ln in Path(s.owners.active_users_file).read_text().splitlines() if ln.strip()}
        elif s.owners.use_admin_active_users_api:
            self._set = {u.lower() for u in client.list_active_usernames()}

    def is_active(self, username: str | None, userkey: str | None = None) -> bool:
        if self._set is not None:
            if not username and userkey:
                u = self.client.get_user(key=userkey)
                username = (u or {}).get("username")
            return bool(username) and username.lower() in self._set
        # Without an authoritative list we can only check the user still resolves.
        u = self.client.get_user(username=username) if username else self.client.get_user(key=userkey)
        return u is not None


def resolve_owner(page: Page, ex: ExtractedPage, s: Settings, active: ActiveUsers) -> OwnerInfo:
    fallback = OwnerInfo(st.esc(s.owners.fallback_owner), s.owners.fallback_owner, None, None, True, "")
    prop = ex.property("Owner")
    if prop is not None:
        m_name = re.search(r'ri:username="([^"]+)"', prop.value_xml)
        m_key = re.search(r'ri:userkey="([^"]+)"', prop.value_xml)
        if m_name or m_key:
            username = m_name.group(1) if m_name else None
            userkey = m_key.group(1) if m_key else None
            if active.is_active(username, userkey):
                return OwnerInfo(prop.value_xml, username or userkey or "", username, userkey, False, "existing Owner property")
            fallback.reason = f"Owner property names an inactive user ({username or userkey})"
            return fallback
        if prop.value_text.strip():
            is_fb = prop.value_text.strip().lower() == s.owners.fallback_owner.lower()
            return OwnerInfo(prop.value_xml, prop.value_text.strip(), None, None, is_fb, "existing Owner property (text)")
    if page.creator_username or page.creator_userkey:
        if active.is_active(page.creator_username, page.creator_userkey):
            return OwnerInfo(user_mention(page.creator_username, page.creator_userkey), page.creator_username or "",
                             page.creator_username, page.creator_userkey, False, "page creator")
        fallback.reason = f"page creator {page.creator_username} is no longer active"
        return fallback
    fallback.reason = "no owner recorded"
    return fallback
