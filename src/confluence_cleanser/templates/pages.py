"""Page templates: How-To and Troubleshooting. Designed for both human readers and AI ingestion:

* Page Properties table first: machine-readable metadata that people can also read, and that
  exports cleanly as YAML front matter.
* Fixed H2 headings in a fixed order, so retrieval can chunk by section.
* Only portable constructs: headings, lists, tables, code blocks, info/warning/note panels.
* Missing information is shown explicitly ("MISSING - owner to supply"), never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..content import storage as st
from ..content.extract import ExtractedPage, TOKEN_RE
from ..content.render import PageBuilder, Renderer, page_link, properties_macro
from .schemas import HowToDoc, Step, TroubleshootDoc

ARCHIVE_MARKER = "(archive link added on approval)"
JIRA_KEY = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b")


@dataclass
class RenderContext:
    page_id: str
    title: str
    owner_xml: str
    date: str
    pipeline_version: str
    cleansing_id: str
    review_cycle: str
    image_panels: dict[str, str] = field(default_factory=dict)
    sensitive_images: int = 0


@dataclass
class RenderResult:
    body: str
    missing_sections: list[str]
    tokens_used: list[str]
    jira_keys: list[str]


def related_jira(page: ExtractedPage) -> list[str]:
    keys = {f.meta.get("key") for f in page.frozen.values() if f.kind == "JIRA" and f.meta.get("key")}
    keys |= set(JIRA_KEY.findall(page.source_text))
    return sorted(k for k in keys if k)


def _properties(ctx: RenderContext, page: ExtractedPage, content_type: str, domain: str, doc, extra: list[tuple[str, str]], jira: list[str]) -> str:
    last_validated = page.property("Last validated")
    ai_status = "Human-authored content, restructured into the standard template by the AI Lab pipeline and approved by a reviewer."
    if ctx.image_panels:
        ai_status += " Includes AI-generated image descriptions."
    rows: list[tuple[str, str]] = [
        ("Content type", st.esc(content_type)),
        ("Domain", st.esc(domain)),
        ("Product / System", st.esc(doc.product_system) or "&#160;"),
        ("Applies to", st.esc(doc.applies_to) or "&#160;"),
        *extra,
        ("Owner", ctx.owner_xml),
        ("Last validated", last_validated.value_xml if last_validated else "Not yet validated"),
        ("Review cycle", st.esc(ctx.review_cycle)),
        ("Related Jira", st.esc(", ".join(jira)) or "&#160;"),
        ("Source page ID", st.esc(ctx.page_id)),
        ("AI status", st.esc(ai_status)),
        ("Cleansed", st.esc(f"{ctx.date} · pipeline v{ctx.pipeline_version} · archive: ") + ARCHIVE_MARKER),
        ("Cleansing ID", st.esc(ctx.cleansing_id)),
    ]
    ours = {k.lower() for k, _ in rows}
    for p in page.properties:  # keep every other existing page property
        if p.key.lower() not in ours:
            rows.append((p.key, p.value_xml))
    return properties_macro(rows)


def _steps(r: Renderer, steps: list[Step]) -> str:
    items = []
    for s in steps:
        if not (s.action or s.details).strip():
            continue
        xml = r.paragraph(s.action) if s.action.strip() else ""
        xml += r.blocks(s.details)
        if s.expected_result.strip():
            xml += f"<p><em>Expected result:</em> {r.inline(s.expected_result)}</p>" if not _has_block(r, s.expected_result) else r.paragraph("Expected result: " + s.expected_result)
        items.append(f"<li>{xml}</li>")
    return f"<ol>{''.join(items)}</ol>" if items else ""


def _has_block(r: Renderer, text: str) -> bool:
    return any(r.page.frozen.get(m.group(0)) and r.page.frozen[m.group(0)].is_block for m in TOKEN_RE.finditer(text))


def _section_list(b: PageBuilder, r: Renderer, heading: str, items: list[str], missing: list[str], required_label: str | None):
    b.h2(heading)
    xml = r.list_items(items)
    if xml:
        b.raw(xml)
    elif required_label:
        b.missing(required_label)
        missing.append(heading)


def _section_text(b: PageBuilder, r: Renderer, heading: str, text: str, missing: list[str], required_label: str | None):
    b.h2(heading)
    xml = r.blocks(text)
    if xml:
        b.raw(xml)
    elif required_label:
        b.missing(required_label)
        missing.append(heading)


def _tail(b: PageBuilder, r: Renderer, related: list[str], unplaced: list[str]):
    if any(x.strip() for x in related):
        b.h2("Related")
        b.raw(r.list_items(related))
    if any(x.strip() for x in unplaced):
        b.h2("Additional notes")
        b.raw("".join(r.blocks(u) for u in unplaced))


def render_howto(doc: HowToDoc, page: ExtractedPage, ctx: RenderContext) -> RenderResult:
    r = Renderer(page, ctx.image_panels)
    b = PageBuilder()
    missing: list[str] = []
    jira = related_jira(page)
    b.raw(_properties(ctx, page, "How-To", "Operational Runbooks & Playbooks", doc, [], jira))
    b.h2("Summary")
    b.raw(r.blocks(doc.summary) or "<p>&#160;</p>")
    if any(w.strip() for w in doc.warnings):
        b.callout("warning", r.list_items(doc.warnings), "Before you begin")
    _section_list(b, r, "Before you start", doc.prerequisites, missing, "Prerequisites and required permissions")
    b.h2("Steps")
    steps_xml = _steps(r, doc.steps)
    if steps_xml:
        b.raw(steps_xml)
    else:
        b.missing("The procedure steps")
        missing.append("Steps")
    _section_list(b, r, "Verify", doc.verification, missing, "How to confirm the procedure worked")
    _section_list(b, r, "Roll back", doc.rollback, missing, "How to undo the change if something goes wrong")
    _tail(b, r, doc.related, doc.unplaced)
    return RenderResult(b.build(), missing, r.used, jira)


def _error_block(r: Renderer, msg: str) -> str:
    m = TOKEN_RE.fullmatch(msg.strip())
    if m and msg.strip() in r.page.frozen:
        return r._block_token(msg.strip())
    safe = msg.replace("]]>", "]]]]><![CDATA[>")
    return (
        '<ac:structured-macro ac:name="code" ac:schema-version="1"><ac:parameter ac:name="language">text</ac:parameter>'
        f"<ac:plain-text-body><![CDATA[{safe}]]></ac:plain-text-body></ac:structured-macro>"
    )


def render_troubleshoot(doc: TroubleshootDoc, page: ExtractedPage, ctx: RenderContext) -> RenderResult:
    r = Renderer(page, ctx.image_panels)
    b = PageBuilder()
    missing: list[str] = []
    jira = related_jira(page)
    plain_errors = [e for e in doc.error_messages if e.strip() and not TOKEN_RE.fullmatch(e.strip())]
    extra = [("Error messages", st.esc(" | ".join(e.strip()[:120] for e in plain_errors)) or "&#160;")]
    b.raw(_properties(ctx, page, "Troubleshooting", "Domain & Product Knowledge", doc, extra, jira))
    b.h2("Summary")
    b.raw(r.blocks(doc.summary) or "<p>&#160;</p>")
    _section_list(b, r, "Symptoms", doc.symptoms, missing, "What the user sees when the problem occurs")
    b.h2("Error messages")
    errs = [e for e in doc.error_messages if e.strip()]
    if errs:
        b.raw("".join(_error_block(r, e) for e in errs))
    else:
        b.raw("<p>No specific error message is documented.</p>")
    _section_text(b, r, "Cause", doc.cause, missing, "The root cause, if known")
    b.h2("Resolution")
    steps_xml = _steps(r, doc.resolution_steps)
    if steps_xml:
        b.raw(steps_xml)
    else:
        b.missing("Resolution steps")
        missing.append("Resolution")
    if any(w.strip() for w in doc.workaround):
        b.h2("Workaround")
        b.raw(r.list_items(doc.workaround))
    _section_text(b, r, "Escalation", doc.escalation, missing, "Who to contact or which team/queue to escalate to")
    _tail(b, r, doc.related, doc.unplaced)
    return RenderResult(b.build(), missing, r.used, jira)


def finalize_archive_link(body: str, archive_title: str) -> str:
    return body.replace(ARCHIVE_MARKER, page_link(archive_title, "archived original"), 1)
