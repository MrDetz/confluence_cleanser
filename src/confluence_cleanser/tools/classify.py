"""Tool 3 (and the router for tools 1 & 2): classify a page and decide what to do with it.

Deterministic heuristics run first; the LLM is called only when they are not confident. This keeps
GPU use down and is reported as a metric (share of pages classified without the LLM).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..config import Settings
from ..confluence.models import Page
from ..content.extract import ExtractedPage
from ..llm.client import CallContext, JSONLLM
from ..prompts import load
from ..templates.schemas import Classification

DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? \d{1,2})\b", re.I)

RULES: dict[str, list[tuple[str, str, float]]] = {
    # type: [(where, regex, weight)]  where in {title, text}
    "meeting_notes": [
        ("title", r"\b(meeting|minutes|mom|stand-?up|sync|1[:-]1|one[- ]on[- ]one|kick-?off|agenda|workshop)\b", 0.5),
        ("text", r"\b(attendees|participants|present:)", 0.3),
        ("text", r"\baction items?\b", 0.25),
        ("text", r"\b(agenda|discussion items?|discussion points?)\b", 0.15),
        ("text", r"- \[[ x]\]", 0.1),
    ],
    "status_update": [
        ("title", r"\b(status( update| report)?|weekly (update|report)|progress report|sitrep)\b", 0.6),
        ("text", r"\b(this week|next week|last week)\b", 0.15),
        ("text", r"\b(rag status|on track|at risk|off track|blocked)\b", 0.2),
    ],
    "retrospective": [
        ("title", r"\bretro(spective)?\b", 0.7),
        ("text", r"what went well", 0.3),
        ("text", r"(what didn.t go well|what could be improved|to improve)", 0.2),
    ],
    "brainstorm": [
        ("title", r"\b(brainstorm\w*|ideas?|ideation|scratch|thoughts|musings)\b", 0.6),
        ("text", r"\b(what if|open questions?|options? to consider)\b", 0.15),
    ],
    "personal_notes": [
        ("title", r"\b(my notes|notes to self|to-?do|scratch ?pad|personal)\b", 0.6),
    ],
    "howto": [
        ("title", r"^(how to|how-to|howto)\b", 0.6),
        ("title", r"\b(guide|set ?up|install\w*|configur\w*|procedure|runbook|playbook|request\w*|onboard\w*|steps)\b", 0.35),
        ("text", r"(^|\n)1\. ", 0.15),
        ("text", r"(^|\n)\s*(1\.|-) (open|click|run|go to|navigate|select|log in|sign in|enter|type|install|download|create)\b", 0.15),
    ],
    "troubleshooting": [
        ("title", r"\b(troubleshoot\w*|error|errors|fail\w*|issue|not working|unable|cannot|can.t|fix\w*|resolv\w*|problem|outage|502|503|500|timeout)\b", 0.45),
        ("text", r"\b(symptoms?|root cause|cause|resolution|workaround)\b", 0.3),
        ("text", r"\b(exception|error:|stack ?trace|failed with)\b", 0.1),
    ],
}

TYPE_DOMAIN = {
    "howto": "OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS",
    "troubleshooting": "DOMAIN_AND_PRODUCT_KNOWLEDGE",
}


@dataclass
class ClassifyResult:
    classification: Classification
    method: str  # heuristic | llm | heuristic_fallback
    heuristic_scores: dict[str, float]
    duration_ms: int


def heuristic(page: Page, ex: ExtractedPage, s: Settings) -> tuple[str, float, dict[str, float], str]:
    labels = {lb.lower() for lb in page.labels}
    title = page.title.lower()
    text = ex.text.lower()[:20000]
    scores: dict[str, float] = {k: 0.0 for k in RULES}
    if labels & {x.lower() for x in s.labels.meeting_signal_labels}:
        scores["meeting_notes"] += 0.95
    if labels & {x.lower() for x in s.labels.howto_signal_labels}:
        scores["howto"] += 0.95
    if labels & {x.lower() for x in s.labels.troubleshoot_signal_labels}:
        scores["troubleshooting"] += 0.95
    for t, rules in RULES.items():
        for where, rx, w in rules:
            hay = title if where == "title" else text
            if re.search(rx, hay, re.I | re.M):
                scores[t] += w
    if DATE_RE.search(page.title):
        scores["meeting_notes"] += 0.15
        scores["status_update"] += 0.1
    scores = {k: round(min(v, 1.0), 3) for k, v in scores.items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    second = ranked[1][1]
    if best_score - second < 0.25:  # ambiguous: penalise so the LLM decides
        best_score = max(0.0, best_score - 0.3)
    reason = f"heuristic: labels={sorted(labels)[:5]}, scores={dict(ranked[:3])}"
    return best, round(best_score, 3), scores, reason


def classify(page: Page, ex: ExtractedPage, s: Settings, llm: JSONLLM | None, run_id: str | None) -> ClassifyResult:
    t0 = time.monotonic()
    best, score, scores, reason = heuristic(page, ex, s)
    if score >= s.classifier.heuristic_accept:
        c = Classification(content_type=best, domain=TYPE_DOMAIN.get(best, "UNKNOWN"), confidence=score, reason=reason)
        return ClassifyResult(c, "heuristic", scores, int((time.monotonic() - t0) * 1000))
    if llm is None:
        c = Classification(content_type=best if score > 0 else "other", domain=TYPE_DOMAIN.get(best, "UNKNOWN"),
                           confidence=score, reason=reason + " (no LLM available)")
        return ClassifyResult(c, "heuristic_fallback", scores, int((time.monotonic() - t0) * 1000))
    text = ex.text[: s.classifier.max_chars_for_classification]
    system, user = load(
        "classify", title=page.title, space=page.space_key, labels=", ".join(page.labels) or "(none)",
        headings=" | ".join(ex.headings[:30]) or "(none)", text=text,
    )
    c = llm.complete_json(purpose="classify", system=system, user=user, schema=Classification,
                          ctx=CallContext(run_id, page.id, "classifier"))
    c.confidence = max(0.0, min(1.0, float(c.confidence)))
    return ClassifyResult(c, "llm", scores, int((time.monotonic() - t0) * 1000))


def decide_action(c: Classification, s: Settings, tools: set[str]) -> tuple[str, str]:
    """Returns (action, note). Actions: exclude | howto | troubleshoot | none | needs_human."""
    if c.confidence < s.classifier.min_confidence:
        return "needs_human", f"low confidence ({c.confidence:.2f}) - route to a data steward"
    if c.content_type in s.classifier.tacit_types:
        return ("exclude", "tacit content") if "tag" in tools else ("none", "tacit, but tag tool not selected")
    if c.content_type == "howto":
        return ("howto", "") if "howto" in tools else ("none", "howto tool not selected")
    if c.content_type == "troubleshooting":
        return ("troubleshoot", "") if "troubleshoot" in tools else ("none", "troubleshoot tool not selected")
    return "none", f"{c.content_type}: no tool for this type yet"
