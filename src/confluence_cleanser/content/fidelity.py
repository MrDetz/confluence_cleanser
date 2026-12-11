"""Deterministic checks that the model restructured content without losing or inventing anything.

These checks are the main guard against hallucination and run on every transformation.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .extract import TOKEN_RE, ExtractedPage

_WORD = re.compile(r"[a-z][a-z0-9'_-]{3,}")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_URL = re.compile(r"https?://[^\s)\]>\"'`]+")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.:/,-]\d+)+(?![\w])|(?<![\w.])\d{2,}(?![\w])")

STOPWORDS = set(
    """this that with from have will your they them then than there their what when where which while would could should
    into onto also just only very more most some such each other these those been being were does done make made using
    used once about after before again here over under above below need needs must shall like want please note page
    section following follow refer step steps""".split()
)
# Words the template or light editing may add without changing meaning.
EDITORIAL = set(
    """click open select choose enter type navigate go ensure confirm verify check run execute start stop restart wait
    review sign log login logout save apply update install configure create delete remove copy paste press expand
    access required requires prerequisite prerequisites permission permissions account accounts result results expected
    successful successfully appears displayed shown complete completed completes issue issues problem symptom symptoms
    cause resolution workaround escalate escalation contact team support summary purpose procedure applies version
    versions environment environments system systems product products optional mandatory first next finally then
    should displays display message messages error errors window screen dialog button field menu option options tab""".split()
)


def _norm(s: str) -> str:
    s = s.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", s).strip().lower()


def _words(s: str) -> set[str]:
    return {w for w in _WORD.findall(TOKEN_RE.sub(" ", s.lower())) if w not in STOPWORDS}


@dataclass
class FidelityReport:
    status: str = "pass"  # pass | warn | fail
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    coverage: float | None = None
    novelty: float | None = None
    missing_tokens: list[str] = field(default_factory=list)
    unknown_tokens: list[str] = field(default_factory=list)
    duplicate_tokens: list[str] = field(default_factory=list)
    invented_code: list[str] = field(default_factory=list)
    invented_urls: list[str] = field(default_factory=list)
    invented_numbers: list[str] = field(default_factory=list)
    non_verbatim: list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.failures.append(msg)
        self.status = "fail"

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        if self.status == "pass":
            self.status = "warn"

    def to_dict(self) -> dict:
        return asdict(self)


def check(
    page: ExtractedPage,
    output_strings: list[str],
    verbatim: list[str] | None = None,
    coverage_fail: float = 0.70,
    coverage_warn: float = 0.85,
    novel_warn: float = 0.20,
    novel_fail: float = 0.40,
) -> FidelityReport:
    rep = FidelityReport()
    out_text = "\n".join(s for s in output_strings if s)
    src_norm = _norm(page.source_text)
    src_digits = re.sub(r"\s+", "", page.source_text.lower())

    # 1. Frozen elements: every one placed, none invented
    seen = Counter(m.group(0) for m in TOKEN_RE.finditer(out_text))
    src_tokens = set(page.frozen)
    rep.missing_tokens = sorted(src_tokens - set(seen))
    rep.unknown_tokens = sorted(set(seen) - src_tokens)
    for tok, n in seen.items():
        if n > 1 and tok in page.frozen:
            if page.frozen[tok].kind in ("LINK",):
                rep.warn(f"link {tok} placed {n} times")
            else:
                rep.duplicate_tokens.append(tok)
    if rep.missing_tokens:
        rep.fail(f"frozen elements dropped: {', '.join(rep.missing_tokens)}")
    if rep.unknown_tokens:
        rep.fail(f"invented element tokens: {', '.join(rep.unknown_tokens)}")
    if rep.duplicate_tokens:
        rep.fail(f"elements duplicated: {', '.join(rep.duplicate_tokens)}")

    # 2. Inline code, URLs and numbers must come from the source
    for span in _CODE_SPAN.findall(out_text):
        if _norm(span) and _norm(span) not in src_norm:
            rep.invented_code.append(span)
    for url in _URL.findall(out_text):
        url = url.rstrip(".,;:")
        if url.lower() not in page.source_text.lower():
            rep.invented_urls.append(url)
    for num in _NUMBER.findall(TOKEN_RE.sub(" ", out_text)):
        if num.lower() not in src_digits:
            rep.invented_numbers.append(num)
    if rep.invented_code:
        rep.fail(f"commands/values not in source: {rep.invented_code[:5]}")
    if rep.invented_urls:
        rep.fail(f"URLs not in source: {rep.invented_urls[:5]}")
    if rep.invented_numbers:
        rep.fail(f"numbers not in source: {rep.invented_numbers[:5]}")

    # 3. Fields that must be copied exactly (e.g. error messages)
    for v in verbatim or []:
        if v and _norm(v) not in src_norm:
            rep.non_verbatim.append(v)
    if rep.non_verbatim:
        rep.fail(f"text that must be verbatim was altered or invented: {rep.non_verbatim[:3]}")

    # 4. Coverage (nothing lost) and novelty (nothing added)
    src_words = _words(TOKEN_RE.sub(" ", page.text))
    out_words = _words(out_text)
    if len(src_words) >= 15:
        rep.coverage = round(len(src_words & out_words) / len(src_words), 3)
        if rep.coverage < coverage_fail:
            rep.fail(f"content coverage {rep.coverage:.0%} below {coverage_fail:.0%} - source content may be lost")
        elif rep.coverage < coverage_warn:
            rep.warn(f"content coverage {rep.coverage:.0%} below {coverage_warn:.0%}")
    if out_words:
        all_src = _words(page.source_text)
        novel = out_words - all_src - EDITORIAL
        rep.novelty = round(len(novel) / len(out_words), 3)
        if rep.novelty > novel_fail:
            rep.fail(f"{rep.novelty:.0%} of words are not in the source - possible invented content: {sorted(novel)[:10]}")
        elif rep.novelty > novel_warn:
            rep.warn(f"{rep.novelty:.0%} new words (light editing?): {sorted(novel)[:10]}")
    return rep
