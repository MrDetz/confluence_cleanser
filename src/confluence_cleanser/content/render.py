"""Render LLM-produced text fields back into storage XHTML, restoring frozen elements exactly."""
from __future__ import annotations

import re

from markdown_it import MarkdownIt

from . import storage as st
from .extract import TOKEN_RE, ExtractedPage

_MD = MarkdownIt("commonmark", {"xhtmlOut": True, "html": False, "breaks": True, "linkify": False})
_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
_NUMBER = re.compile(r"^\s*\d+[.)]\s+(.*)$")


class Renderer:
    """Converts a text field (light Markdown + ⟦tokens⟧) into storage XHTML blocks."""

    def __init__(self, page: ExtractedPage, image_panels: dict[str, str] | None = None):
        self.page = page
        self.image_panels = image_panels or {}  # IMG token -> panel XML to place right after the image
        self.used: list[str] = []

    # -------------------------------------------------------------- inline
    def inline(self, text: str) -> str:
        html = _MD.renderInline(text.strip())

        def repl(m: re.Match) -> str:
            fz = self.page.frozen.get(m.group(0))
            if fz is None:
                return st.esc(m.group(0))
            self.used.append(fz.token)
            return fz.xml

        return TOKEN_RE.sub(repl, html)

    def _block_token(self, tok: str) -> str:
        fz = self.page.frozen[tok]
        self.used.append(tok)
        out = fz.xml
        if fz.kind == "IMG":
            panel = self.image_panels.get(tok) or self.page.ai_descriptions.get(tok)
            if panel:
                out += panel
        return out

    def _split(self, text: str) -> list[tuple[str, str]]:
        """Split text into ('text', s) and ('block', token) segments."""
        segs: list[tuple[str, str]] = []
        pos = 0
        for m in TOKEN_RE.finditer(text):
            fz = self.page.frozen.get(m.group(0))
            if fz is None or not fz.is_block:
                continue
            segs.append(("text", text[pos:m.start()]))
            segs.append(("block", m.group(0)))
            pos = m.end()
        segs.append(("text", text[pos:]))
        return [(k, v) for k, v in segs if k == "block" or v.strip()]

    def paragraph(self, text: str) -> str:
        out = []
        for kind, val in self._split(text):
            out.append(self._block_token(val) if kind == "block" else f"<p>{self.inline(val)}</p>")
        return "".join(out)

    def blocks(self, text: str | None) -> str:
        """A multi-paragraph field. Supports '- ' bullets and '1. ' numbered lines."""
        if not text or not text.strip():
            return ""
        out = []
        for para in re.split(r"\n\s*\n", text.strip()):
            lines = [ln for ln in para.splitlines() if ln.strip()]
            if lines and all(_BULLET.match(ln) for ln in lines):
                out.append(self.list_items([_BULLET.match(ln).group(1) for ln in lines], ordered=False))
            elif lines and all(_NUMBER.match(ln) for ln in lines):
                out.append(self.list_items([_NUMBER.match(ln).group(1) for ln in lines], ordered=True))
            else:
                out.append(self.paragraph(para))
        return "".join(out)

    def list_items(self, items: list[str], ordered: bool = False) -> str:
        items = [i for i in items if i and i.strip()]
        if not items:
            return ""
        tag = "ol" if ordered else "ul"
        return f"<{tag}>" + "".join(f"<li>{self.paragraph(i)}</li>" for i in items) + f"</{tag}>"


# ---------------------------------------------------------------------- page building blocks
def macro(name: str, body_xml: str = "", params: dict[str, str] | None = None) -> str:
    p = "".join(f'<ac:parameter ac:name="{st.esc(k)}">{st.esc(v)}</ac:parameter>' for k, v in (params or {}).items())
    rich = f"<ac:rich-text-body>{body_xml}</ac:rich-text-body>" if body_xml else ""
    return f'<ac:structured-macro ac:name="{name}" ac:schema-version="1">{p}{rich}</ac:structured-macro>'


def properties_macro(rows: list[tuple[str, str]]) -> str:
    """Page Properties (details) macro. Values are storage XHTML."""
    trs = "".join(f"<tr><th>{st.esc(k)}</th><td>{v or '&#160;'}</td></tr>" for k, v in rows)
    return macro("details", f"<table><tbody>{trs}</tbody></table>")


def user_mention(username: str | None = None, userkey: str | None = None) -> str:
    if userkey:
        return f'<ac:link><ri:user ri:userkey="{st.esc(userkey)}"/></ac:link>'
    return f'<ac:link><ri:user ri:username="{st.esc(username or "")}"/></ac:link>'


def page_link(title: str, text: str | None = None) -> str:
    body = f"<ac:plain-text-link-body><![CDATA[{text}]]></ac:plain-text-link-body>" if text else ""
    return f'<ac:link><ri:page ri:content-title="{st.esc(title)}"/>{body}</ac:link>'


class PageBuilder:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def raw(self, xml: str) -> "PageBuilder":
        if xml:
            self.parts.append(xml)
        return self

    def h2(self, title: str) -> "PageBuilder":
        self.parts.append(f"<h2>{st.esc(title)}</h2>")
        return self

    def callout(self, kind: str, body_xml: str, title: str = "") -> "PageBuilder":
        if body_xml:
            self.parts.append(macro(kind, body_xml, {"title": title} if title else None))
        return self

    def missing(self, what: str) -> "PageBuilder":
        self.parts.append(
            macro("note", f"<p><strong>MISSING - owner to supply:</strong> {st.esc(what)}</p>", {"title": "Missing information"})
        )
        return self

    def build(self) -> str:
        return "".join(self.parts)
