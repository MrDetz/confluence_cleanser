"""Turn a storage-format page into an LLM-friendly text view.

Anything the model must not rewrite (tables, code blocks, images, Jira macros, links, other macros)
is *frozen*: replaced by a token such as ⟦TABLE-1⟧ and kept byte-for-byte for the renderer to
restore. The model only moves tokens around; it never sees or edits their XML.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from lxml import etree

from . import storage as st

TOKEN_RE = re.compile(r"⟦([A-Z]+)-(\d+)⟧")
BR = "\u2028"
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
CONTAINERS = {"div", "section", "article", "body", "ac:layout", "ac:layout-section", "ac:layout-cell", "ac:rich-text-body", "center"}
BLOCK_TAGS = {"p", "ul", "ol", "table", "pre", "blockquote", "hr", "ac:task-list", "dl"} | set(HEADINGS) | CONTAINERS
CALLOUT_MACROS = {"info", "note", "warning", "tip", "panel"}
CODE_MACROS = {"code", "noformat"}
FLATTEN_MACROS = {"excerpt", "section", "column", "div"}
INLINE_TEXT_TAGS = {"span", "font", "sup", "sub", "u", "s", "strike", "del", "ins", "small", "big", "abbr", "cite", "q", "label"}
BLOCK_KINDS = {"TABLE", "CODE", "IMG"}
INLINE_MACROS = {"status", "jira", "anchor", "user-mention"}

PROPERTY_ALIASES = {
    "owner": "Owner",
    "page owner": "Owner",
    "document owner": "Owner",
}


_SPACE = r"[ \t\r\n\f\v\u00a0\u200b\u202f]+"


def _ws(s: str | None) -> str:
    return re.sub(_SPACE, " ", s or "")


def _collapse(s: str) -> str:
    s = re.sub(_SPACE, " ", s)
    s = re.sub(rf" ?{BR} ?", BR, s)
    return s.strip().replace(BR, "\n")


def _cell_text(cell) -> str:
    """Text of a table cell with user mentions and page links spelled out."""
    parts = [_ws(cell.text)]
    for el in cell:
        q = st.qname(el)
        if q == "ac:link":
            user = page = None
            for ch in el.iter():
                if st.qname(ch) == "ri:user":
                    user = st.attr(ch, "ri:username") or st.attr(ch, "ri:userkey")
                elif st.qname(ch) == "ri:page":
                    page = st.attr(ch, "ri:content-title")
            label = _ws(" ".join(t for c in el if st.qname(c) in ("ac:plain-text-link-body", "ac:link-body") for t in c.itertext()))
            parts.append(f"@{user}" if user else (label.strip() or page or ""))
        else:
            parts.append(_cell_text(el))
        parts.append(_ws(el.tail))
    return _collapse("".join(parts))


@dataclass
class Frozen:
    token: str
    kind: str  # IMG TABLE CODE JIRA LINK MACRO
    xml: str
    inline: bool
    preview: str
    meta: dict = field(default_factory=dict)

    @property
    def is_block(self) -> bool:
        return self.kind in BLOCK_KINDS or not self.inline


@dataclass
class PageProperty:
    key: str
    value_text: str
    value_xml: str


@dataclass
class ExtractedPage:
    text: str
    frozen: dict[str, Frozen]
    properties: list[PageProperty]
    ai_descriptions: dict[str, str]  # IMG token -> existing AI description panel XML
    source_text: str  # every human-visible word in the page, for fidelity checks
    headings: list[str]
    stats: dict

    def frozen_appendix(self, code_chars: int = 600, table_chars: int = 1200) -> str:
        lines = []
        for tok, fz in self.frozen.items():
            pv = fz.preview
            limit = code_chars if fz.kind == "CODE" else table_chars
            if len(pv) > limit:
                pv = pv[:limit] + " …(truncated)"
            lines.append(f"{tok} = {fz.kind.lower()}: {pv}")
        return "\n".join(lines) if lines else "(none)"

    def tokens_of(self, kind: str) -> list[str]:
        return [t for t, f in self.frozen.items() if f.kind == kind]

    def property(self, key: str) -> PageProperty | None:
        for p in self.properties:
            if p.key.lower() == key.lower():
                return p
        return None


class Extractor:
    def __init__(self, skip_panel_titles: tuple[str, ...] = (), ai_panel_title: str = "AI-generated image description"):
        self.counters: dict[str, int] = defaultdict(int)
        self.frozen: dict[str, Frozen] = {}
        self.properties: list[PageProperty] = []
        self.ai_descriptions: dict[str, str] = {}
        self.headings: list[str] = []
        self.skip_titles = {t.strip().lower() for t in skip_panel_titles}
        self.ai_panel_title = ai_panel_title.strip().lower()
        self._last_img: str | None = None

    # ------------------------------------------------------------------ freezing
    def _freeze(self, kind: str, el: etree._Element, inline: bool, preview: str, meta: dict | None = None) -> str:
        self.counters[kind] += 1
        tok = f"⟦{kind}-{self.counters[kind]}⟧"
        self.frozen[tok] = Frozen(tok, kind, st.to_string(el), inline, preview.strip(), meta or {})
        if kind == "IMG":
            self._last_img = tok
        return tok

    def _freeze_image(self, el, inline: bool) -> str:
        meta: dict = {"alt": st.attr(el, "ac:alt") or st.attr(el, "ac:title") or ""}
        for ch in el:
            q = st.qname(ch)
            if q == "ri:attachment":
                meta["filename"] = st.attr(ch, "ri:filename")
                for sub in ch:
                    if st.qname(sub) == "ri:page":
                        meta["other_page"] = st.attr(sub, "ri:content-title")
            elif q == "ri:url":
                meta["url"] = st.attr(ch, "ri:value")
        name = meta.get("filename") or meta.get("url") or "unknown"
        pv = f"image '{name}'" + (f" (alt text: {meta['alt']})" if meta["alt"] else "")
        return self._freeze("IMG", el, inline, pv, meta)

    def _freeze_table(self, el) -> str:
        rows = []
        for tr in el.iter("tr"):
            cells = [_collapse(_ws(" ".join(c.itertext()))) for c in tr if isinstance(c.tag, str) and c.tag.lower() in ("td", "th")]
            if cells:
                rows.append(cells)
        width = max((len(r) for r in rows), default=0)
        md_lines = []
        for i, r in enumerate(rows):
            r = r + [""] * (width - len(r))
            md_lines.append("| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in r) + " |")
            if i == 0:
                md_lines.append("|" + "---|" * width)
        md = "\n".join(md_lines)
        header = ", ".join(rows[0]) if rows else ""
        pv = f"table with {len(rows)} rows; columns: {header}\n{md}"
        return self._freeze("TABLE", el, False, pv, {"markdown": md, "rows": len(rows), "cols": width})

    def _freeze_code(self, el, language: str = "") -> str:
        if st.qname(el) == "pre":
            code = "".join(el.itertext())
        else:
            body = st.macro_child(el, "ac:plain-text-body")
            code = "".join(body.itertext()) if body is not None else ""
            language = st.macro_param(el, "language") or language
        pv = (f"code block ({language})" if language else "code block") + "\n" + code
        return self._freeze("CODE", el, False, pv, {"code": code, "language": language})

    def _freeze_jira(self, el, inline: bool) -> str:
        key = st.macro_param(el, "key")
        jql = st.macro_param(el, "jqlQuery")
        pv = f"Jira issue {key}" if key else f"Jira query: {jql or '?'}"
        return self._freeze("JIRA", el, inline, pv, {"key": key, "jql": jql})

    def _freeze_link(self, el) -> str:
        meta: dict = {}
        text = ""
        for ch in el:
            q = st.qname(ch)
            if q == "ri:page":
                meta["page"] = st.attr(ch, "ri:content-title")
                meta["space"] = st.attr(ch, "ri:space-key")
            elif q == "ri:user":
                meta["user"] = st.attr(ch, "ri:username") or st.attr(ch, "ri:userkey")
            elif q == "ri:attachment":
                meta["attachment"] = st.attr(ch, "ri:filename")
            elif q == "ri:url":
                meta["url"] = st.attr(ch, "ri:value")
            elif q in ("ac:plain-text-link-body", "ac:link-body"):
                text = _collapse(_ws("".join(ch.itertext())))
        if st.attr(el, "ac:anchor"):
            meta["anchor"] = st.attr(el, "ac:anchor")
        if "user" in meta:
            pv = f"mention of user @{meta['user']}"
        elif "attachment" in meta:
            pv = f"link to attachment '{meta['attachment']}'"
        elif "page" in meta:
            pv = f"link to page '{meta['page']}'"
        elif "url" in meta:
            pv = f"link to {meta['url']}"
        else:
            pv = "link" + (f" to anchor '{meta['anchor']}'" if "anchor" in meta else "")
        if text:
            pv += f" (link text: '{text}')"
            meta["text"] = text
        return self._freeze("LINK", el, True, pv, meta)

    def _freeze_macro(self, el, inline: bool) -> str:
        name = st.macro_name(el) or st.qname(el)
        params = {st.attr(c, "ac:name"): "".join(c.itertext()).strip() for c in el if st.qname(c) == "ac:parameter"}
        txt = _collapse(_ws(" ".join(t for c in el if st.qname(c) != "ac:parameter" for t in c.itertext())))[:300]
        pv = f"Confluence macro '{name}'" + (f" {params}" if params else "") + (f" content: {txt}" if txt else "")
        return self._freeze("MACRO", el, inline, pv, {"name": name, "params": params})

    # ------------------------------------------------------------------ inline
    def _inline_children(self, el) -> str:
        parts = [_ws(el.text)]
        for ch in el:
            parts.append(self._inline(ch))
            parts.append(_ws(ch.tail))
        return "".join(parts)

    def _inline(self, el) -> str:
        q = st.qname(el)
        if q == "#comment":
            return ""
        if q in ("strong", "b"):
            inner = self._inline_children(el)
            return f"**{inner.strip()}**" if inner.strip() else inner
        if q in ("em", "i"):
            inner = self._inline_children(el)
            return f"*{inner.strip()}*" if inner.strip() else inner
        if q in ("code", "tt", "kbd", "samp"):
            inner = "".join(el.itertext())
            return f"`{inner.strip()}`" if inner.strip() else inner
        if q == "a":
            inner = self._inline_children(el).strip()
            href = el.get("href") or ""
            if not href:
                return inner
            if not inner or inner == href:
                return href
            return f"[{inner}]({href})"
        if q == "br":
            return BR
        if q == "ac:link":
            return self._freeze_link(el)
        if q == "ac:image":
            return self._freeze_image(el, inline=True)
        if q == "ac:structured-macro":
            name = st.macro_name(el)
            if name in CODE_MACROS:
                return self._freeze_code(el)
            if name == "jira":
                return self._freeze_jira(el, inline=True)
            return self._freeze_macro(el, inline=True)
        if q in ("ac:emoticon", "ac:placeholder") or q.startswith("ri:"):
            return ""
        if q == "time":
            return el.get("datetime", "")
        if q in BLOCK_TAGS:  # block inside inline context (bad HTML): flatten
            return " " + " ".join(self._block(el)) + " "
        return self._inline_children(el)

    # ------------------------------------------------------------------ blocks
    def _is_block(self, el) -> bool:
        q = st.qname(el)
        if q in BLOCK_TAGS:
            return True
        if q == "ac:structured-macro":
            parent = el.getparent()
            at_block_level = parent is None or st.qname(parent) in CONTAINERS | {"root", "blockquote"}
            return at_block_level or st.macro_name(el) not in INLINE_MACROS
        if q == "ac:image":
            parent = el.getparent()
            return parent is not None and st.qname(parent) in CONTAINERS | {"root"}
        return False

    def _blocks(self, parent) -> list[str]:
        out: list[str] = []
        buf = [_ws(parent.text)]

        def flush():
            txt = _collapse("".join(buf))
            if txt:
                out.append(txt)
            buf.clear()

        for ch in parent:
            if self._is_block(ch):
                flush()
                out.extend(self._block(ch))
            else:
                buf.append(self._inline(ch))
            buf.append(_ws(ch.tail))
        flush()
        return out

    def _list(self, el, depth: int) -> list[str]:
        ordered = st.qname(el) == "ol"
        lines: list[str] = []
        idx = 0
        for li in el:
            if not isinstance(li.tag, str) or st.qname(li) != "li":
                continue
            idx += 1
            parts = [_ws(li.text)]
            nested: list[str] = []
            for ch in li:
                q = st.qname(ch)
                if q in ("ul", "ol"):
                    nested.extend(self._list(ch, depth + 1))
                elif q == "p" or q in HEADINGS:
                    parts.append(" " + self._inline_children(ch) + " ")
                elif self._is_block(ch):
                    parts.append(" " + " ".join(self._block(ch)) + " ")
                else:
                    parts.append(self._inline(ch))
                parts.append(_ws(ch.tail))
            bullet = f"{idx}." if ordered else "-"
            text = _collapse("".join(parts)).replace("\n", " ")
            lines.append("  " * depth + f"{bullet} {text}")
            lines.extend(nested)
        return lines

    def _task_list(self, el) -> list[str]:
        lines = []
        for task in el:
            if st.qname(task) != "ac:task":
                continue
            status = ""
            body = ""
            for ch in task:
                if st.qname(ch) == "ac:task-status":
                    status = "".join(ch.itertext()).strip()
                elif st.qname(ch) == "ac:task-body":
                    body = _collapse(self._inline_children(ch))
            lines.append(f"- [{'x' if status == 'complete' else ' '}] {body}")
        return ["\n".join(lines)] if lines else []

    def _capture_properties(self, el) -> None:
        body = st.macro_child(el, "ac:rich-text-body")
        if body is None:
            return
        for tr in body.iter("tr"):
            cells = [c for c in tr if isinstance(c.tag, str) and c.tag.lower() in ("td", "th")]
            if len(cells) < 2:
                continue
            key = _collapse(_ws(" ".join(cells[0].itertext())))
            if not key:
                continue
            key = PROPERTY_ALIASES.get(key.lower(), key)
            self.properties.append(PageProperty(key, _cell_text(cells[1]), st.inner_xml(cells[1])))

    def _block(self, el) -> list[str]:
        q = st.qname(el)
        if q == "#comment" or q == "hr":
            return []
        if q == "p":
            txt = _collapse(self._inline_children(el))
            return [txt] if txt else []
        if q in HEADINGS:
            txt = _collapse(self._inline_children(el)).replace("\n", " ")
            if not txt:
                return []
            self.headings.append(txt)
            return ["#" * HEADINGS[q] + " " + txt]
        if q in ("ul", "ol"):
            lines = self._list(el, 0)
            return ["\n".join(lines)] if lines else []
        if q == "dl":
            return [_collapse(_ws(" ".join(el.itertext())))]
        if q == "table":
            return [self._freeze_table(el)]
        if q == "pre":
            return [self._freeze_code(el)]
        if q == "blockquote":
            inner = self._blocks(el)
            return ["\n".join("> " + ln for b in inner for ln in b.splitlines())] if inner else []
        if q == "ac:task-list":
            return self._task_list(el)
        if q == "ac:image":
            return [self._freeze_image(el, inline=False)]
        if q == "ac:structured-macro":
            return self._macro_block(el)
        if q in CONTAINERS or q in INLINE_TEXT_TAGS:
            return self._blocks(el)
        return self._blocks(el)

    def _macro_block(self, el) -> list[str]:
        name = st.macro_name(el) or ""
        if name in CODE_MACROS:
            return [self._freeze_code(el)]
        if name == "jira":
            return [self._freeze_jira(el, inline=False)]
        if name == "details":
            self._capture_properties(el)
            return []
        if name in CALLOUT_MACROS:
            title = (st.macro_param(el, "title") or "").strip()
            if title.lower() == self.ai_panel_title:
                if self._last_img:
                    self.ai_descriptions[self._last_img] = st.to_string(el)
                return []
            if title.lower() in self.skip_titles:
                return []
            body = st.macro_child(el, "ac:rich-text-body")
            inner = self._blocks(body) if body is not None else []
            label = name.capitalize() + (f" - {title}" if title else "")
            if not inner:
                return [f"> **{label}**"]
            if len(inner) == 1 and not re.match(r"^\s*(-|\d+\.) ", inner[0]):
                lines = [f"**{label}:** " + inner[0]]
            else:
                lines = [f"**{label}:**", *inner]
            return ["\n".join("> " + ln for b in lines for ln in b.splitlines())]
        if name == "expand":
            title = st.macro_param(el, "title") or "Details"
            body = st.macro_child(el, "ac:rich-text-body")
            return [f"**{title}**"] + (self._blocks(body) if body is not None else [])
        if name in FLATTEN_MACROS:
            body = st.macro_child(el, "ac:rich-text-body")
            return self._blocks(body) if body is not None else []
        return [self._freeze_macro(el, inline=False)]

    # ------------------------------------------------------------------ entry
    def run(self, body: str) -> ExtractedPage:
        root = st.parse(body)
        blocks = self._blocks(root)
        text = "\n\n".join(b for b in blocks if b.strip())
        source = TOKEN_RE.sub(" ", text) + "\n" + "\n".join(f.preview for f in self.frozen.values())
        source += "\n" + "\n".join(f"{p.key}: {p.value_text}" for p in self.properties)
        stats = {
            "words": len(re.findall(r"\w+", TOKEN_RE.sub(" ", text))),
            "chars": len(text),
            "headings": len(self.headings),
            **{f"n_{k.lower()}": v for k, v in self.counters.items()},
        }
        return ExtractedPage(text, self.frozen, self.properties, self.ai_descriptions, source, self.headings, stats)


def extract(body: str, skip_panel_titles: tuple[str, ...] = (), ai_panel_title: str = "AI-generated image description") -> ExtractedPage:
    return Extractor(skip_panel_titles, ai_panel_title).run(body)


# ---------------------------------------------------------------------- markdown export
def panel_text(panel_xml: str) -> str:
    """Plain text of an AI image-description panel: body only, without the title or the footer line."""
    root = st.parse(panel_xml)
    parts: list[str] = []
    for body in root.iter(st.AC + "rich-text-body"):
        for el in body:
            if el.find(".//sub") is not None or st.qname(el) == "sub":
                continue
            if st.qname(el) == "ul":
                parts.append("; ".join(_collapse(_ws(" ".join(li.itertext()))) for li in el.iter("li")) + ".")
            else:
                parts.append(_collapse(_ws(" ".join(el.itertext()))))
    return " ".join(p for p in parts if p)


def to_markdown(page: ExtractedPage, attachments_rel: str = "attachments", jira_base_url: str = "") -> str:
    """Portable Markdown for the export store: tokens expanded into Markdown equivalents."""

    def repl(m: re.Match) -> str:
        fz = page.frozen.get(m.group(0))
        if fz is None:
            return m.group(0)
        k, meta = fz.kind, fz.meta
        if k == "IMG":
            src = f"{attachments_rel}/{meta['filename']}" if meta.get("filename") else meta.get("url", "")
            out = f"![{meta.get('alt') or meta.get('filename') or 'image'}]({src})"
            panel = page.ai_descriptions.get(fz.token)
            if panel:
                out += f" *[AI-generated image description: {panel_text(panel)}]*"
            return out
        if k == "TABLE":
            return "\n\n" + meta.get("markdown", "") + "\n\n"
        if k == "CODE":
            return f"\n\n```{meta.get('language', '')}\n{meta.get('code', '').strip(chr(10))}\n```\n\n"
        if k == "JIRA":
            key = meta.get("key")
            if key and jira_base_url:
                return f"[{key}]({jira_base_url.rstrip('/')}/browse/{key})"
            return key or f"(Jira query: {meta.get('jql')})"
        if k == "LINK":
            text = meta.get("text")
            if "user" in meta:
                return f"@{meta['user']}"
            if "attachment" in meta:
                return f"[{text or meta['attachment']}]({attachments_rel}/{meta['attachment']})"
            if "page" in meta:
                return f"[[{meta['page']}]]" if not text else f"[[{meta['page']}|{text}]]"
            if "url" in meta:
                return f"[{text or meta['url']}]({meta['url']})"
            return text or ""
        if k == "MACRO":
            return f"<!-- confluence macro: {meta.get('name')} -->"
        return ""

    out = TOKEN_RE.sub(repl, page.text)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() + "\n"
