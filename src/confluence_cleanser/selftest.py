"""End-to-end self-test: fake Confluence + stub LLM + the synthetic corpus. No network, no GPU.

Exercises select -> plan -> apply-tags -> propose -> reviewer actions (approve, edit+approve,
reject via labels) -> sync -> archive checks -> metrics -> export.
"""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

from .config import Settings
from .confluence.fake import FakeConfluence
from .content import storage as st
from .llm.stub import StubLLM
from .logutil import configure
from .metrics.ledger import Ledger
from .metrics.report import write_reports
from .paths import DataPaths
from .workflow.engine import Engine


def default_corpus() -> Path:
    for p in (Path.cwd() / "synthetic_corpus", Path(__file__).resolve().parents[2] / "synthetic_corpus", Path("/app/synthetic_corpus")):
        if p.exists():
            return p
    raise FileNotFoundError("synthetic_corpus folder not found; pass --corpus")


def run(corpus: Path | None = None, home: Path | None = None, quiet: bool = True) -> dict:
    corpus = corpus or default_corpus()
    home = home or Path(tempfile.mkdtemp(prefix="cleanser-selftest-"))
    paths = DataPaths(home)
    paths.ensure()
    configure(paths.log_file, quiet=quiet)
    s = Settings(home=home, operator="selftest")
    s.owners.steward_usernames = ["steward1"]
    s.owners.use_admin_active_users_api = True  # production should use this or an LDAP export file
    client = FakeConfluence.from_corpus(corpus)
    ledger = Ledger(paths.db)
    llm = StubLLM(corpus, ledger)
    clock = lambda: datetime(2026, 12, 10, 23, 30, 0)  # noqa: E731
    eng = Engine(s, client, llm, ledger, paths, clock)
    checks: list[tuple[str, bool]] = []
    orig_labels = {pid: list(p.labels) for pid, p in client.pages.items()}

    spaces = sorted({p.space_key for p in client.pages.values()})
    run_id = eng.select(pages=[pid for sp in spaces for pid in client.space_page_ids(sp)], label="selftest")
    rows = eng.plan(run_id)
    by_id = {r.page_id: r for r in rows}
    checks.append(("plan produced a row for every page", len(rows) == len(client.pages)))
    checks.append(("no planning errors", not [r for r in rows if r.status == "error"]))
    checks.append(("nothing written to Confluence during plan", not [c for c in client.calls if c[0] in ("create", "update", "label", "delete")]))

    departed = [r for r in rows if client.pages[r.page_id].creator == "rgupta" and r.action in ("howto", "troubleshoot")]
    checks.append(("departed owner replaced by data steward fallback", bool(departed) and all(r.owner_fallback for r in departed)))

    tagged = eng.apply_tags(run_id)
    checks.append(("tacit pages tagged", len(tagged) >= 3))
    checks.append(("tagged pages carry ai-ingest-exclude", all(s.labels.exclude in client.get_page(r.page_id).labels for r in tagged)))

    proposed = eng.propose(run_id)
    checks.append(("proposals created", len(proposed) >= 3))
    pending = eng.pending_reviews()

    # reviewer actions through labels on the [PROPOSED] pages
    actions = {}
    for i, state in enumerate(pending):
        prop_id = state["proposed_page_id"]
        if i == 0:
            client.add_labels(prop_id, [s.labels.approve_signal]); actions[state["page_id"]] = "approve"
        elif i == 1:
            p = client.get_page(prop_id)
            client.update_page(prop_id, p.title, p.body.replace("</h2>", "</h2>", 1) + "<p>Reviewer added a note.</p>", p.version)
            client.add_labels(prop_id, [s.labels.approve_signal]); actions[state["page_id"]] = "edit+approve"
        elif i == 2:
            client.add_labels(prop_id, [s.labels.reject_signal + "-formatting"]); actions[state["page_id"]] = "reject"
    result = eng.sync_reviews()
    checks.append(("two approvals synced", len(result["approved"]) == 2))
    checks.append(("one rejection synced", len(result["rejected"]) == 1))
    checks.append(("no sync errors", not result["errors"]))

    for pid, act in actions.items():
        page = client.get_page(pid)
        state = ledger.page(pid)
        if act.endswith("approve"):
            arch = client.get_page(state["archive_page_id"])
            checks.append((f"[{pid}] original updated in place (same id, new version)", page.version >= 2 and pid == page.id))
            checks.append((f"[{pid}] archive copy holds original body", client.pages[pid].history[0] in arch.body))
            checks.append((f"[{pid}] archive labelled and excluded", {s.labels.archive, s.labels.exclude} <= set(arch.labels)))
            checks.append((f"[{pid}] archive attachments copied", {a.title for a in client.list_attachments(pid)} <= {a.title for a in client.list_attachments(arch.id)}))
            checks.append((f"[{pid}] archive edit-restricted", client.pages[arch.id].restricted_editors is not None))
            checks.append((f"[{pid}] review notes removed", s.review.notes_title not in page.body))
            checks.append((f"[{pid}] archive link filled in", "archive link added on approval" not in page.body))
            checks.append((f"[{pid}] proposal page removed", client.pages[state["proposed_page_id"]].trashed))
            checks.append((f"[{pid}] kb + reviewed labels", s.labels.reviewed in page.labels and
                           (s.labels.howto in page.labels or s.labels.troubleshoot in page.labels)))
            checks.append((f"[{pid}] original labels kept", set(page.labels) >= set(orig_labels[pid])))
            checks.append((f"[{pid}] no ai-altered label", "ai-altered" not in page.labels))
            checks.append((f"[{pid}] body well-formed", st.is_well_formed(page.body)))
            if act == "edit+approve":
                checks.append((f"[{pid}] reviewer edit kept", "Reviewer added a note." in page.body))
        else:
            checks.append((f"[{pid}] rejected page untouched", page.version == 1 and s.labels.review_pending not in page.labels))

    # titles stay unique per space even after archiving
    for sp in spaces:
        titles = [p.title for p in client.pages.values() if p.space_key == sp and not p.trashed]
        checks.append((f"titles unique in {sp}", len(titles) == len(set(titles))))

    # idempotency: a second plan over the same pages skips cleansed / pending ones
    run2 = eng.select(pages=list(actions), label="rerun")
    rows2 = eng.plan(run2)
    checks.append(("re-plan skips already-cleansed pages", all(r.status == "skip" for r in rows2 if actions.get(r.page_id, "").endswith("approve"))))

    m = write_reports(ledger, paths)
    checks.append(("metrics computed", m["quality"]["approved"] == 2 and m["llm"]["calls"] > 0))
    checks.append(("metrics files written", (paths.metrics_dir / "metrics_summary.md").exists()))
    exported = list(paths.export_dir.rglob("*.md"))
    checks.append(("approved pages exported to Markdown store", len(exported) >= 2))

    failed = [name for name, ok in checks if not ok]
    return {"home": str(home), "run_id": run_id, "checks": len(checks), "failed": failed, "ok": not failed,
            "plan": str(paths.run_dir(run_id) / "plan.md"), "metrics": str(paths.metrics_dir / "metrics_summary.md")}
