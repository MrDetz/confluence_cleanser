import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from confluence_cleanser.config import LLMSettings
from confluence_cleanser.llm.client import CallContext, LiteLLMClient, LLMError
from confluence_cleanser.metrics.ledger import Ledger
from confluence_cleanser.templates.schemas import Classification


class _Handler(BaseHTTPRequestHandler):
    replies: list = []
    requests: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.requests.append({"body": body, "auth": self.headers.get("Authorization")})
        status, content = _Handler.replies.pop(0)
        payload = {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 50, "completion_tokens": 10}}
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _Handler.replies, _Handler.requests = [], []
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


GOOD = json.dumps({"content_type": "howto", "domain": "OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS", "confidence": 0.9, "reason": "steps"})


def test_request_shape_and_ledger(server, tmp_path):
    ledger = Ledger(tmp_path / "db.sqlite")
    cfg = LLMSettings(base_url=server, model="gemma-4-31b", extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    _Handler.replies = [(200, GOOD)]
    out = LiteLLMClient(cfg, "sk-test", ledger).complete_json(
        purpose="classify", system="sys", user="usr", schema=Classification, ctx=CallContext("run1", "123", "classifier"))
    assert out.content_type == "howto"
    req = _Handler.requests[0]
    assert req["auth"] == "Bearer sk-test"
    b = req["body"]
    assert b["model"] == "gemma-4-31b" and b["temperature"] == 0.0
    assert b["response_format"]["type"] == "json_schema" and b["response_format"]["json_schema"]["name"] == "Classification"
    assert b["metadata"] == {"tool": "classifier", "purpose": "classify", "run_id": "run1", "page_id": "123"}
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    rows = ledger.query("SELECT * FROM llm_calls")
    assert rows[0]["status"] == "success" and rows[0]["prompt_tokens"] == 50 and rows[0]["tool"] == "classifier"


def test_invalid_output_is_retried_with_feedback(server, tmp_path):
    ledger = Ledger(tmp_path / "db.sqlite")
    _Handler.replies = [(200, "not json"), (200, "```json\n" + GOOD + "\n```")]
    out = LiteLLMClient(LLMSettings(base_url=server), "", ledger).complete_json(
        purpose="classify", system="s", user="u", schema=Classification, ctx=CallContext(None, None, "classifier"))
    assert out.confidence == 0.9
    second = _Handler.requests[1]["body"]["messages"]
    assert second[-1]["role"] == "user" and "not valid JSON" in second[-1]["content"]
    assert [r["status"] for r in ledger.query("SELECT status FROM llm_calls ORDER BY id")] == ["invalid_output", "success"]


def test_gives_up_after_retries(server, tmp_path):
    _Handler.replies = [(200, "nope"), (200, "still nope")]
    with pytest.raises(LLMError):
        LiteLLMClient(LLMSettings(base_url=server), "", Ledger(tmp_path / "db.sqlite")).complete_json(
            purpose="classify", system="s", user="u", schema=Classification, ctx=CallContext(None, None, "classifier"))


def test_images_sent_as_data_urls(server, tmp_path):
    from confluence_cleanser.templates.schemas import ImageDescription

    _Handler.replies = [(200, json.dumps({"image_kind": "screenshot", "description": "x", "visible_text": [], "contains_sensitive": False, "sensitive_notes": ""}))]
    LiteLLMClient(LLMSettings(base_url=server), "", None).complete_json(
        purpose="describe_image", system="s", user="u", schema=ImageDescription, ctx=CallContext(None, None, "image_describer"),
        images=[(b"\x89PNG....", "image/png")])
    content = _Handler.requests[0]["body"]["messages"][1]["content"]
    assert content[1]["type"] == "image_url" and content[1]["image_url"]["url"].startswith("data:image/png;base64,")
