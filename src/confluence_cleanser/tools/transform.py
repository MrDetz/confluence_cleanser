"""Tools 1 & 2: How-To and Troubleshooting normalizers.

LLM restructures into a schema -> deterministic fidelity checks -> deterministic rendering into
the page template. The model never writes storage XHTML.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..config import Settings
from ..confluence.models import Page
from ..content import fidelity
from ..content.extract import ExtractedPage
from ..llm.client import CallContext, JSONLLM, estimate_tokens
from ..prompts import load
from ..templates.pages import RenderContext, RenderResult, render_howto, render_troubleshoot
from ..templates.schemas import HowToDoc, TroubleshootDoc, doc_strings

TOOLS = {
    "howto": ("howto", HowToDoc, render_howto),
    "troubleshoot": ("troubleshoot", TroubleshootDoc, render_troubleshoot),
}


class TooLong(Exception):
    pass


@dataclass
class TransformResult:
    doc: HowToDoc | TroubleshootDoc
    fidelity: fidelity.FidelityReport
    duration_ms: int


def transform(tool: str, page: Page, ex: ExtractedPage, s: Settings, llm: JSONLLM, run_id: str | None) -> TransformResult:
    prompt_name, schema, _ = TOOLS[tool]
    system, user = load(prompt_name, title=page.title, space=page.space_key, text=ex.text, frozen=ex.frozen_appendix())
    if estimate_tokens(system + user) > s.llm.max_input_tokens:
        raise TooLong(f"page is ~{estimate_tokens(system + user)} tokens (limit {s.llm.max_input_tokens})")
    t0 = time.monotonic()
    doc = llm.complete_json(purpose=f"transform_{tool}", system=system, user=user, schema=schema, ctx=CallContext(run_id, page.id, tool))
    verbatim = [e for e in getattr(doc, "error_messages", []) if e.strip() and "⟦" not in e]
    f = s.fidelity
    rep = fidelity.check(ex, doc_strings(doc), verbatim, f.coverage_fail, f.coverage_warn, f.novel_warn, f.novel_fail)
    return TransformResult(doc, rep, int((time.monotonic() - t0) * 1000))


def render(tool: str, doc, ex: ExtractedPage, ctx: RenderContext) -> RenderResult:
    return TOOLS[tool][2](doc, ex, ctx)
