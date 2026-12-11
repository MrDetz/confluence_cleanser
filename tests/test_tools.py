from pathlib import Path

from confluence_cleanser.config import Settings
from confluence_cleanser.confluence.fake import FakeConfluence
from confluence_cleanser.content.extract import extract
from confluence_cleanser.tools.classify import decide_action, heuristic
from confluence_cleanser.tools.images import redact
from confluence_cleanser.templates.schemas import Classification
from confluence_cleanser.workflow.engine import strip_review_notes

CORPUS = Path(__file__).resolve().parents[1] / "synthetic_corpus"


def test_heuristics_confident_on_clear_tacit_pages():
    fc = FakeConfluence.from_corpus(CORPUS)
    s = Settings()
    for pid, expected in [("300010", "meeting_notes"), ("300013", "retrospective"), ("100013", "meeting_notes")]:
        page = fc.get_page(pid)
        best, score, _, _ = heuristic(page, extract(page.body), s)
        assert best == expected and score >= s.classifier.heuristic_accept, (pid, best, score)


def test_meeting_notes_about_a_procedure_are_still_meeting_notes():
    fc = FakeConfluence.from_corpus(CORPUS)
    page = fc.get_page("100013")  # minutes that list deployment steps
    best, _, _, _ = heuristic(page, extract(page.body), Settings())
    assert best == "meeting_notes"


def test_low_confidence_goes_to_human():
    s = Settings()
    c = Classification(content_type="howto", domain="UNKNOWN", confidence=0.4, reason="x")
    assert decide_action(c, s, {"howto"})[0] == "needs_human"


def test_tool_selection_respected():
    s = Settings()
    c = Classification(content_type="meeting_notes", domain="UNKNOWN", confidence=0.95, reason="x")
    assert decide_action(c, s, {"howto"})[0] == "none"
    assert decide_action(c, s, {"tag"})[0] == "exclude"


def test_redaction():
    text, n = redact("password: hunter2 token=abc123 contact bob@example.com or 416-555-0199 Bearer eyJhbGciOiJIUzI1NiJ9xx")
    assert "hunter2" not in text and "abc123" not in text and "bob@example.com" not in text and "555-0199" not in text
    assert "eyJhbGci" not in text and n >= 5


def test_redaction_keeps_ordinary_paths_and_versions():
    text, n = redact("Open /opt/application/configuration/settings/production/app.yaml on version 10.2.20")
    assert n == 0 and "10.2.20" in text


def test_strip_review_notes_keeps_reviewer_content():
    body = ('<ac:structured-macro ac:name="note"><ac:parameter ac:name="title">AI REVIEW NOTES - removed automatically on approval</ac:parameter>'
            "<ac:rich-text-body><p>x</p></ac:rich-text-body></ac:structured-macro><h2>Summary</h2><p>Keep me &amp; this</p>")
    out = strip_review_notes(body, "AI REVIEW NOTES - removed automatically on approval")
    assert "AI REVIEW NOTES" not in out and "<h2>Summary</h2>" in out and "Keep me &amp; this" in out


def test_labels_never_contain_colons():
    s = Settings()
    for name, value in s.labels.model_dump().items():
        values = value if isinstance(value, list) else [value]
        assert all(":" not in v for v in values), name
