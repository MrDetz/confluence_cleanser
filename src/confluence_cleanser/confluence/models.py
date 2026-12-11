from __future__ import annotations

from dataclasses import dataclass, field


class ConfluenceError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class Page:
    id: str
    title: str
    space_key: str
    version: int
    body: str  # storage format XHTML
    labels: list[str] = field(default_factory=list)
    ancestors: list[tuple[str, str]] = field(default_factory=list)  # [(id, title)] root first
    creator_username: str | None = None
    creator_userkey: str | None = None
    last_modified: str | None = None
    last_modifier: str | None = None
    url: str | None = None

    @property
    def parent_id(self) -> str | None:
        return self.ancestors[-1][0] if self.ancestors else None


@dataclass
class Attachment:
    id: str
    title: str  # file name
    media_type: str
    size: int
    download_path: str  # relative download link
