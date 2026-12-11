"""Deterministic stand-in for the LLM, driven by a corpus's golden files.

Used by `cleanser selftest`, by tests, and to dry-run the pipeline without GPUs. It returns the
golden output for a page, so it exercises everything *except* the model's own judgement.
Use `cleanser eval` with the real model to measure that.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml
from pydantic import BaseModel

from ..metrics.ledger import Ledger
from ..templates.schemas import Classification, HowToDoc, ImageDescription, TroubleshootDoc
from .client import CallContext, LLMError


class StubLLM:
    model_name = "stub"

    def __init__(self, corpus_dir: Path, ledger: Ledger | None = None):
        self.ledger = ledger
        self.meta: dict[str, dict] = {}
        self.golden: dict[str, dict] = {}
        for meta_file in Path(corpus_dir).glob("*/*/meta.yaml"):
            meta = yaml.safe_load(meta_file.read_text(encoding="utf-8"))
            pid = str(meta["id"])
            self.meta[pid] = meta
            g = meta_file.parent / "golden.json"
            if g.exists():
                self.golden[pid] = json.loads(g.read_text(encoding="utf-8"))

    def complete_json(self, *, purpose, system, user, schema, ctx: CallContext, images=None) -> BaseModel:
        pid = str(ctx.page_id)
        if schema is Classification:
            m = self.meta.get(pid)
            if not m and ctx.page_id is None:  # connectivity check
                m = {"expected_type": "howto", "expected_domain": "OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS"}
            if not m:
                raise LLMError(f"stub has no metadata for page {pid}")
            obj = Classification(content_type=m["expected_type"], domain=m.get("expected_domain", "UNKNOWN"),
                                 confidence=float(m.get("stub_confidence", 0.93)), reason="stub: corpus metadata")
        elif schema in (HowToDoc, TroubleshootDoc):
            if pid not in self.golden:
                raise LLMError(f"stub has no golden output for page {pid}")
            obj = schema.model_validate(self.golden[pid])
        elif schema is ImageDescription:
            obj = ImageDescription(image_kind="screenshot",
                                   description="A screenshot of the application screen referenced in this step.",
                                   visible_text=["Settings"], contains_sensitive=False)
        else:
            raise LLMError(f"stub cannot produce {schema.__name__}")
        if self.ledger:
            self.ledger.llm_call(run_id=ctx.run_id, page_id=ctx.page_id, tool=ctx.tool, purpose=purpose, model="stub",
                                 attempt=1, status="success", http_status=200, latency_ms=1, prompt_tokens=len(user) // 4,
                                 completion_tokens=200, schema_valid=1)
        return obj
