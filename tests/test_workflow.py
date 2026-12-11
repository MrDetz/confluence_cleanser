from datetime import datetime
from pathlib import Path

import pytest

from confluence_cleanser.cli import main
from confluence_cleanser.config import Settings
from confluence_cleanser.confluence.fake import FakeConfluence
from confluence_cleanser.confluence.models import ConfluenceError
from confluence_cleanser.llm.stub import StubLLM
from confluence_cleanser.metrics.ledger import Ledger
from confluence_cleanser.metrics.report import write_reports
from confluence_cleanser.paths import DataPaths
from confluence_cleanser.selftest import run as selftest_run
from confluence_cleanser.workflow.engine import Engine, WorkflowError

CORPUS = Path(__file__).resolve().parents[1] / "synthetic_corpus"


def make_engine(tmp_path, **fake_kwargs):
    paths = DataPaths(tmp_path)
    paths.ensure()
    s = Settings(home=tmp_path, operator="test")
    s.owners.use_admin_active_users_api = True
    client = FakeConfluence.from_corpus(CORPUS)
    for k, v in fake_kwargs.items():
        setattr(client, k, v)
    ledger = Ledger(paths.db)
    eng = Engine(s, client, StubLLM(CORPUS, ledger), ledger, paths, lambda: datetime(2026, 12, 10, 9, 0, 0))
    return eng, client, s, paths, ledger


def test_selftest_passes(tmp_path):
    res = selftest_run(CORPUS, tmp_path)
    assert res["ok"], res["failed"]


def test_plan_is_read_only(tmp_path):
    eng, client, *_ = make_engine(tmp_path)
    run = eng.select(space="OPS")
    eng.plan(run)
    assert not [c for c in client.calls if c[0] in ("create", "update", "delete", "label")]


def test_propose_refuses_if_page_changed_after_plan(tmp_path):
    eng, client, *_ = make_engine(tmp_path)
    run = eng.select(pages=["100010"], tools=["howto"])
    eng.plan(run)
    p = client.get_page("100010")
    client.update_page("100010", p.title, p.body + "<p>late edit</p>", p.version)
    assert eng.propose(run) == []


def test_approve_refuses_if_original_changed_during_review(tmp_path):
    eng, client, *_ = make_engine(tmp_path)
    run = eng.select(pages=["200010"], tools=["troubleshoot"])
    eng.plan(run)
    eng.propose(run)
    p = client.get_page("200010")
    client.update_page("200010", p.title, p.body + "<p>edited while in review</p>", p.version)
    with pytest.raises(WorkflowError):
        eng.approve("200010", "tester")
    assert "edited while in review" in client.get_page("200010").body  # untouched


def test_archive_failure_leaves_original_untouched(tmp_path, monkeypatch):
    eng, client, *_ = make_engine(tmp_path)
    run = eng.select(pages=["100010"], tools=["howto", "images"])
    eng.plan(run)
    eng.propose(run)
    before = client.get_page("100010")

    def broken_upload(*a, **k):
        raise ConfluenceError("disk full", 500)

    monkeypatch.setattr(client, "upload_attachment", broken_upload)
    with pytest.raises(ConfluenceError):
        eng.approve("100010", "tester")
    after = client.get_page("100010")
    assert after.version == before.version and after.body == before.body


def test_restriction_unsupported_is_reported_not_fatal(tmp_path):
    eng, client, s, paths, ledger = make_engine(tmp_path, restriction_supported=False)
    run = eng.select(pages=["200012"], tools=["troubleshoot"])
    eng.plan(run)
    eng.propose(run)
    eng.approve("200012", "tester")
    report = (paths.run_dir(run) / "run_report.md").read_text()
    assert "edit restriction could not be applied" in report


def test_metrics_value_and_tool_counts(tmp_path):
    eng, client, s, paths, ledger = make_engine(tmp_path)
    run = eng.select(space="PROD")
    eng.plan(run)
    eng.propose(run)
    for st_ in eng.pending_reviews():
        eng.approve(st_["page_id"], "tester")
    m = write_reports(ledger, paths)
    assert m["knowledge"]["troubleshoot_standardized"] == 3
    assert m["quality"]["first_pass_approval_rate"] == 1.0
    assert m["value"]["net_hours_saved"] > 0
    tools = {t["tool"]: t for t in m["tools"]}
    assert tools["troubleshoot"]["success"] >= 3 and tools["archive"]["success"] == 3
    for f in ("metrics_summary.md", "value_metrics.csv", "tool_metrics.csv", "raw_llm_calls.csv"):
        assert (paths.metrics_dir / f).exists()


def test_cli_write_commands_require_yes(tmp_path, capsys):
    home = tmp_path / "home"
    assert main(["init", "--home", str(home)]) == 0
    capsys.readouterr()
    cfg = home / "config" / "settings.yaml"
    cfg.write_text(cfg.read_text().replace('base_url: "https://wiki.example.internal"', f'base_url: "fake:{CORPUS}"')
                   .replace('base_url: "http://litellm.example.internal:4000/v1"', f'base_url: "stub:{CORPUS}"'))
    assert main(["--json", "--home", str(home), "select", "--pages", "300010"]) == 0
    import json

    run_id = json.loads(capsys.readouterr().out)["run_id"]
    assert main(["--home", str(home), "plan", run_id]) == 0
    capsys.readouterr()
    assert main(["--json", "--home", str(home), "apply-tags", run_id]) == 2
    assert "confirmation_required" in capsys.readouterr().out
