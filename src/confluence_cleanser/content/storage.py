"""Parsing and serialising Confluence storage format (XHTML with ac:/ri: elements)."""
from __future__ import annotations

import hashlib
import html.entities
import re

from lxml import etree

AC_NS = "http://atlassian.com/content"
RI_NS = "http://atlassian.com/resource/identifier"
NSMAP = {"ac": AC_NS, "ri": RI_NS}
AC = "{%s}" % AC_NS
RI = "{%s}" % RI_NS

_XML_BASIC = {"amp", "lt", "gt", "quot", "apos"}
_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_NS_DECL_RE = re.compile(r'\s+xmlns:(ac|ri)="[^"]*"')


def _entities_to_numeric(s: str) -> str:
    def repl(m: re.Match) -> str:
        name = m.group(1)
        if name in _XML_BASIC:
            return m.group(0)
        cp = html.entities.name2codepoint.get(name)
        return f"&#{cp};" if cp is not None else f"&amp;{name};"

    return _ENTITY_RE.sub(repl, s)


def parse(body: str) -> etree._Element:
    """Parse a storage-format body into a <root> element carrying the ac/ri namespaces."""
    wrapped = f'<root xmlns:ac="{AC_NS}" xmlns:ri="{RI_NS}">{_entities_to_numeric(body or "")}</root>'
    parser = etree.XMLParser(recover=True, resolve_entities=False, strip_cdata=False, remove_comments=False)
    root = etree.fromstring(wrapped.encode("utf-8"), parser)
    if root is None:  # pragma: no cover - recover=True nearly always yields a root
        root = etree.fromstring(f'<root xmlns:ac="{AC_NS}" xmlns:ri="{RI_NS}"/>'.encode())
    return root


def to_string(el: etree._Element, with_tail: bool = False) -> str:
    """Serialise one element back to storage format (namespace declarations removed)."""
    s = etree.tostring(el, encoding="unicode", with_tail=with_tail)
    return _NS_DECL_RE.sub("", s)


def inner_xml(root: etree._Element) -> str:
    parts = [_escape(root.text or "")]
    for child in root:
        parts.append(to_string(child, with_tail=True))
    return "".join(parts)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def is_well_formed(body: str) -> bool:
    wrapped = f'<root xmlns:ac="{AC_NS}" xmlns:ri="{RI_NS}">{_entities_to_numeric(body)}</root>'
    try:
        etree.fromstring(wrapped.encode("utf-8"), etree.XMLParser(recover=False, resolve_entities=False))
        return True
    except etree.XMLSyntaxError:
        return False


def qname(el: etree._Element) -> str:
    """'ac:image', 'p', 'ri:attachment' ..."""
    tag = el.tag
    if not isinstance(tag, str):
        return "#comment"
    if tag.startswith(AC):
        return "ac:" + tag[len(AC):]
    if tag.startswith(RI):
        return "ri:" + tag[len(RI):]
    return tag.lower()


def attr(el: etree._Element, name: str) -> str | None:
    """Read ac:/ri:/plain attributes by prefixed name."""
    if name.startswith("ac:"):
        return el.get(AC + name[3:])
    if name.startswith("ri:"):
        return el.get(RI + name[3:])
    return el.get(name)


def macro_name(el: etree._Element) -> str | None:
    return attr(el, "ac:name") if qname(el) == "ac:structured-macro" else None


def macro_param(el: etree._Element, name: str) -> str | None:
    for child in el:
        if qname(child) == "ac:parameter" and attr(child, "ac:name") == name:
            return "".join(child.itertext()).strip()
    return None


def macro_child(el: etree._Element, name: str) -> etree._Element | None:
    for child in el:
        if qname(child) == name:
            return child
    return None


def content_hash(body: str) -> str:
    """Stable hash of a storage body, insensitive to whitespace between tags."""
    norm = re.sub(r">\s+<", "><", (body or "").strip())
    norm = re.sub(r"\s+", " ", norm)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def esc(text: str) -> str:
    """Escape text for inclusion in storage XHTML."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
