"""Tiny structured logger: JSON lines to <home>/logs and readable lines to stderr."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_LOG_FILE: Path | None = None
_QUIET = False


def configure(log_file: Path | None, quiet: bool = False) -> None:
    global _LOG_FILE, _QUIET
    _LOG_FILE = log_file
    _QUIET = quiet


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(level: str, msg: str, **fields) -> None:
    rec = {"ts": now_iso(), "level": level, "msg": msg, **fields}
    if _LOG_FILE is not None:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")
    if not _QUIET or level in ("WARN", "ERROR"):
        extra = " ".join(f"{k}={v}" for k, v in fields.items())
        print(f"[{level}] {msg} {extra}".rstrip(), file=sys.stderr)


def info(msg: str, **f) -> None:
    log("INFO", msg, **f)


def warn(msg: str, **f) -> None:
    log("WARN", msg, **f)


def error(msg: str, **f) -> None:
    log("ERROR", msg, **f)
