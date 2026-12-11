"""Prompt files. Each has a '## SYSTEM' and '## USER' section; $placeholders are filled at runtime."""
from __future__ import annotations

from pathlib import Path
from string import Template

_DIR = Path(__file__).parent


def load(name: str, **values: str) -> tuple[str, str]:
    raw = (_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, rest = raw.split("## SYSTEM", 1)
    system, user = rest.split("## USER", 1)
    return system.strip(), Template(user.strip()).safe_substitute(**values)
