"""Local SQLite ledger: page state, content hashes, and every tool event and LLM call.

This is the on-prem system of record for metrics. Nothing here depends on LiteLLM's paid
metrics features or on any external service.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ..logutil import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, created_at TEXT, operator TEXT, selection TEXT, tools TEXT,
  status TEXT, finished_at TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS pages(
  page_id TEXT PRIMARY KEY, space_key TEXT, title TEXT, url TEXT,
  source_hash TEXT, source_version INTEGER,
  content_type TEXT, domain TEXT, classify_confidence REAL, classify_method TEXT,
  action TEXT, status TEXT, last_run_id TEXT,
  proposed_page_id TEXT, proposed_hash TEXT, archive_page_id TEXT,
  cleansed_hash TEXT, cleansed_version INTEGER, cleansed_at TEXT,
  owner TEXT, owner_is_fallback INTEGER DEFAULT 0, excluded INTEGER DEFAULT 0,
  images_described INTEGER DEFAULT 0, sensitive_images INTEGER DEFAULT 0, missing_sections INTEGER DEFAULT 0,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, page_id TEXT, space_key TEXT,
  tool TEXT, event TEXT, status TEXT, duration_ms INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS llm_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, page_id TEXT, tool TEXT, purpose TEXT,
  model TEXT, attempt INTEGER, status TEXT, http_status INTEGER, latency_ms INTEGER,
  prompt_tokens INTEGER, completion_tokens INTEGER, schema_valid INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, page_id TEXT, run_id TEXT, tool TEXT, space_key TEXT,
  proposed_at TEXT, decided_at TEXT, decision TEXT, reviewer TEXT, edited INTEGER, reason TEXT);
CREATE INDEX IF NOT EXISTS ix_events_run ON events(run_id);
CREATE INDEX IF NOT EXISTS ix_events_tool ON events(tool, event, status);
CREATE INDEX IF NOT EXISTS ix_llm_tool ON llm_calls(tool, status);
"""

PAGE_COLUMNS = {
    "space_key", "title", "url", "source_hash", "source_version", "content_type", "domain", "classify_confidence",
    "classify_method", "action", "status", "last_run_id", "proposed_page_id", "proposed_hash", "archive_page_id",
    "cleansed_hash", "cleansed_version", "cleansed_at", "owner", "owner_is_fallback", "excluded",
    "images_described", "sensitive_images", "missing_sections",
}


class Ledger:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ------------------------------------------------------------- runs
    def start_run(self, run_id: str, operator: str, selection: dict, tools: list[str]) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO runs(run_id, created_at, operator, selection, tools, status) VALUES (?,?,?,?,?,?)",
                (run_id, now_iso(), operator, json.dumps(selection), ",".join(tools), "selected"),
            )

    def set_run_status(self, run_id: str, status: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE runs SET status=?, finished_at=? WHERE run_id=?", (status, now_iso(), run_id))

    def run(self, run_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def runs(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM runs ORDER BY created_at DESC")]

    # ------------------------------------------------------------- pages
    def page(self, page_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM pages WHERE page_id=?", (str(page_id),)).fetchone()
        return dict(row) if row else None

    def upsert_page(self, page_id: str, **fields: Any) -> None:
        bad = set(fields) - PAGE_COLUMNS
        if bad:
            raise ValueError(f"unknown page columns: {bad}")
        fields["updated_at"] = now_iso()
        with self.tx() as c:
            if c.execute("SELECT 1 FROM pages WHERE page_id=?", (str(page_id),)).fetchone():
                sets = ", ".join(f"{k}=?" for k in fields)
                c.execute(f"UPDATE pages SET {sets} WHERE page_id=?", (*fields.values(), str(page_id)))
            else:
                cols = ", ".join(["page_id", *fields])
                qs = ", ".join("?" * (len(fields) + 1))
                c.execute(f"INSERT INTO pages({cols}) VALUES ({qs})", (str(page_id), *fields.values()))

    def pages_with_status(self, status: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM pages WHERE status=? ORDER BY space_key, title", (status,))]

    # ------------------------------------------------------------- events / llm calls / reviews
    def event(self, run_id: str | None, page_id: str | None, tool: str, event: str, status: str,
              space_key: str | None = None, duration_ms: int | None = None, **detail: Any) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO events(ts, run_id, page_id, space_key, tool, event, status, duration_ms, detail) VALUES (?,?,?,?,?,?,?,?,?)",
                (now_iso(), run_id, page_id, space_key, tool, event, status, duration_ms, json.dumps(detail, default=str) if detail else None),
            )

    def llm_call(self, **f: Any) -> None:
        cols = ["ts", "run_id", "page_id", "tool", "purpose", "model", "attempt", "status", "http_status",
                "latency_ms", "prompt_tokens", "completion_tokens", "schema_valid", "error"]
        f.setdefault("ts", now_iso())
        with self.tx() as c:
            c.execute(f"INSERT INTO llm_calls({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [f.get(k) for k in cols])

    def open_review(self, page_id: str, run_id: str, tool: str, space_key: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO reviews(page_id, run_id, tool, space_key, proposed_at, decision) VALUES (?,?,?,?,?, 'pending')",
                (page_id, run_id, tool, space_key, now_iso()),
            )

    def close_review(self, page_id: str, decision: str, reviewer: str, edited: bool, reason: str = "") -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE reviews SET decided_at=?, decision=?, reviewer=?, edited=?, reason=? "
                "WHERE id = (SELECT id FROM reviews WHERE page_id=? AND decision='pending' ORDER BY id DESC LIMIT 1)",
                (now_iso(), decision, reviewer, int(edited), reason, page_id),
            )

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params)]

    def close(self) -> None:
        self.conn.close()
