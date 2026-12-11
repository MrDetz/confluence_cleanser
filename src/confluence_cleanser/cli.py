"""`cleanser` command line. Designed for operators and for coding agents (pi-coder):

* Every command accepts --json for machine-readable output.
* Every command that writes to Confluence refuses to run without --yes, and prints what it would do.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

from . import __version__, logutil
from .config import Settings, default_home, load_settings, settings_template
from .metrics.ledger import Ledger
from .paths import DataPaths

EXIT_NEEDS_CONFIRM = 2


# ---------------------------------------------------------------------- wiring
def make_client(s: Settings):
    url = s.confluence.base_url
    if url.startswith("fake:"):
        from .confluence.fake import FakeConfluence

        logutil.warn("using in-memory FAKE Confluence (nothing persists between commands)")
        return FakeConfluence.from_corpus(Path(url[5:]))
    from .confluence.client import ConfluenceClient

    return ConfluenceClient(url, s.secret(s.confluence.token_env), s.confluence.verify_tls, s.confluence.timeout_s, s.confluence.page_size)


def make_llm(s: Settings, ledger: Ledger):
    if s.llm.base_url.startswith("stub:"):
        from .llm.stub import StubLLM

        return StubLLM(Path(s.llm.base_url[5:]), ledger)
    from .llm.client import LiteLLMClient

    return LiteLLMClient(s.llm, s.secret(s.llm.api_key_env), ledger)


class Ctx:
    def __init__(self, args):
        self.args = args
        self.s = load_settings(Path(args.home) if args.home else None)
        self.paths = DataPaths(self.s.home)
        self.paths.ensure()
        logutil.configure(self.paths.log_file, quiet=args.json)
        self.ledger = Ledger(self.paths.db)
        self._client = None
        self._llm = None
        self._engine = None

    @property
    def client(self):
        if self._client is None:
            self._client = make_client(self.s)
        return self._client

    @property
    def llm(self):
        if self._llm is None:
            self._llm = make_llm(self.s, self.ledger)
        return self._llm

    @property
    def engine(self):
        if self._engine is None:
            from .workflow.engine import Engine

            self._engine = Engine(self.s, self.client, self.llm, self.ledger, self.paths)
        return self._engine


def out(args, data, text: str | None = None) -> None:
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text if text is not None else json.dumps(data, indent=2, default=str))


def needs_yes(args, what: str) -> bool:
    if getattr(args, "yes", False):
        return False
    out(args, {"status": "confirmation_required", "would": what}, f"Would {what}.\nRe-run with --yes to write to Confluence.")
    return True


def _ids(s: str | None) -> list[str] | None:
    return [x.strip() for x in s.split(",") if x.strip()] if s else None


def tiny_png(w: int = 8, h: int = 8, rgb=(40, 90, 200)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


# ---------------------------------------------------------------------- commands
def cmd_init(args):
    home = Path(args.home).resolve() if args.home else default_home()
    paths = DataPaths(home)
    paths.ensure()
    created = []
    if not paths.settings_file.exists():
        paths.settings_file.write_text(settings_template(), encoding="utf-8")
        created.append(str(paths.settings_file))
    from .metrics.report import load_baselines

    if not paths.baselines_file.exists():
        load_baselines(paths)
        created.append(str(paths.baselines_file))
    Ledger(paths.db).close()
    out(args, {"home": str(home), "created": created},
        f"Data folder ready at {home}\nEdit {paths.settings_file} and {paths.baselines_file}, then run `cleanser check`.")


def cmd_check(args):
    c = Ctx(args)
    res = {"confluence": None, "llm_text": None, "llm_vision": None}
    try:
        me = c.client.current_user()
        res["confluence"] = {"ok": True, "user": me.get("username")}
    except Exception as exc:
        res["confluence"] = {"ok": False, "error": str(exc)[:300]}
    from .llm.client import CallContext
    from .templates.schemas import Classification, ImageDescription

    try:
        r = c.llm.complete_json(purpose="check", system="Classify the page.", schema=Classification,
                                user="TITLE: How to reset your VPN token\nTEXT: 1. Open the portal. 2. Click Reset.",
                                ctx=CallContext(None, None, "check"))
        res["llm_text"] = {"ok": True, "result": r.model_dump()}
    except Exception as exc:
        res["llm_text"] = {"ok": False, "error": str(exc)[:300]}
    if c.s.images.enabled and not c.s.llm.base_url.startswith("stub:"):
        try:
            r = c.llm.complete_json(purpose="check", system="Describe the image.", user="Describe this test image.",
                                    schema=ImageDescription, ctx=CallContext(None, None, "check"), images=[(tiny_png(), "image/png")])
            res["llm_vision"] = {"ok": True, "result": r.model_dump()}
        except Exception as exc:
            res["llm_vision"] = {"ok": False, "error": str(exc)[:300]}
    ok = all(v is None or v.get("ok") for v in res.values())
    out(args, {"ok": ok, **res})
    return 0 if ok else 1


def cmd_select(args):
    c = Ctx(args)
    run_id = c.engine.select(space=args.space, tree=args.tree, pages=_ids(args.pages), cql=args.cql, limit=args.limit,
                             tools=_ids(args.tools), label=args.label or "")
    sel = json.loads((c.paths.run_dir(run_id) / "selection.json").read_text())
    out(args, {"run_id": run_id, "pages": len(sel["page_ids"]), "tools": sel["tools"]},
        f"Run {run_id}: {len(sel['page_ids'])} pages selected, tools {sel['tools']}.\nNext: cleanser plan {run_id}")


def cmd_plan(args):
    c = Ctx(args)
    rows = c.engine.plan(args.run_id, force=args.force)
    from collections import Counter

    summary = {"run_id": args.run_id, "pages": len(rows), "by_status": dict(Counter(r.status for r in rows)),
               "by_action": dict(Counter(r.action for r in rows)), "plan": str(c.paths.run_dir(args.run_id) / "plan.md")}
    out(args, summary, (c.paths.run_dir(args.run_id) / "plan.md").read_text())


def cmd_show(args):
    c = Ctx(args)
    f = c.paths.run_dir(args.run_id) / "plan.json"
    data = json.loads(f.read_text()) if f.exists() else []
    out(args, data, (c.paths.run_dir(args.run_id) / "plan.md").read_text() if f.exists() else "no plan yet")


def cmd_runs(args):
    c = Ctx(args)
    runs = c.ledger.runs()
    out(args, runs, "\n".join(f"{r['run_id']}  {r['status']:<10} {r['operator']}  tools={r['tools']}" for r in runs) or "no runs")


def cmd_apply_tags(args):
    c = Ctx(args)
    rows = [r for r in c.engine._rows(args.run_id) if r.action == "exclude" and r.status == "ready" and not r.done]
    if _ids(args.pages):
        rows = [r for r in rows if r.page_id in _ids(args.pages)]
    if not rows:
        out(args, {"tagged": [], "note": "nothing to tag in this run"}, "Nothing to tag in this run.")
        return 0
    if needs_yes(args, f"add label '{c.s.labels.exclude}' to {len(rows)} page(s): " + ", ".join(f"{r.page_id} {r.title}" for r in rows[:20])):
        return EXIT_NEEDS_CONFIRM
    done = c.engine.apply_tags(args.run_id, _ids(args.pages))
    out(args, {"tagged": [r.page_id for r in done]}, f"Tagged {len(done)} page(s).")


def cmd_propose(args):
    c = Ctx(args)
    rows = [r for r in c.engine._rows(args.run_id) if r.action in ("howto", "troubleshoot") and r.status == "ready" and not r.done]
    if _ids(args.pages):
        rows = [r for r in rows if r.page_id in _ids(args.pages)]
    if not rows:
        out(args, {"proposed": [], "note": "no How-To/Troubleshooting pages ready in this run"}, "No pages ready to propose in this run.")
        return 0
    if needs_yes(args, f"create {len(rows)} [PROPOSED] review page(s) for: " + ", ".join(f"{r.page_id} {r.title}" for r in rows[:20])):
        return EXIT_NEEDS_CONFIRM
    done = c.engine.propose(args.run_id, _ids(args.pages))
    out(args, {"proposed": [r.page_id for r in done]}, f"Created {len(done)} proposal page(s). Reviewers add ai-approve / ai-reject labels; then run `cleanser sync-reviews --yes`.")


def cmd_reviews(args):
    c = Ctx(args)
    p = c.engine.pending_reviews()
    out(args, p, "\n".join(f"{r['page_id']}  {r['space_key']}  {r['title']}  -> proposal {r['proposed_page_id']}  owner={r['owner']}" for r in p) or "no pending reviews")


def cmd_sync(args):
    c = Ctx(args)
    if needs_yes(args, f"act on reviewer labels for {len(c.engine.pending_reviews())} pending proposal(s) (approve = archive + update original)"):
        return EXIT_NEEDS_CONFIRM
    res = c.engine.sync_reviews()
    out(args, res)


def cmd_approve(args):
    c = Ctx(args)
    if needs_yes(args, f"archive page {args.page_id}, then replace it with its reviewed proposal"):
        return EXIT_NEEDS_CONFIRM
    out(args, c.engine.approve(args.page_id, args.reviewer, via="cli"))


def cmd_reject(args):
    c = Ctx(args)
    if needs_yes(args, f"reject the proposal for page {args.page_id} and remove the proposal page"):
        return EXIT_NEEDS_CONFIRM
    c.engine.reject(args.page_id, args.reason, args.reviewer, via="cli")
    out(args, {"rejected": args.page_id})


def cmd_untag(args):
    c = Ctx(args)
    if needs_yes(args, f"remove '{c.s.labels.exclude}' from page {args.page_id}"):
        return EXIT_NEEDS_CONFIRM
    c.engine.untag(args.page_id)
    out(args, {"untagged": args.page_id})


def cmd_metrics(args):
    c = Ctx(args)
    from .metrics.report import write_reports

    m = write_reports(c.ledger, c.paths)
    out(args, m, (c.paths.metrics_dir / "metrics_summary.md").read_text())


def cmd_export(args):
    c = Ctx(args)
    from .export.store import export_page, export_space

    paths = []
    if args.space:
        paths += export_space(c.client, args.space, c.s, c.paths, c.ledger, args.attachments, args.include_archive)
    for pid in _ids(args.pages) or []:
        paths.append(export_page(c.client, pid, c.s, c.paths, c.ledger, args.attachments))
    out(args, {"exported": [str(p) for p in paths]}, f"Exported {len(paths)} page(s) to {c.paths.export_dir}")


def cmd_eval(args):
    c = Ctx(args)
    from .evaluate import run_eval

    res = run_eval(Path(args.corpus), c.s, c.llm, c.ledger, c.paths, llm_only=args.llm_only)
    out(args, res, (Path(res["report"])).read_text())


def cmd_snapshot(args):
    c = Ctx(args)
    from .evaluate import corpus_snapshot

    ids = _ids(args.pages) or []
    if args.space:
        ids += c.client.space_page_ids(args.space)[: args.limit or 50]
    target = c.paths.corpus_dir / args.name
    written = corpus_snapshot(c.client, ids, target, c.s)
    out(args, {"corpus": str(target), "pages": len(written)}, f"Wrote {len(written)} pages to {target}. SMEs: fill in expected_type in each meta.yaml.")


def cmd_selftest(args):
    from .selftest import run

    res = run(Path(args.corpus) if args.corpus else None, Path(args.home) if args.home else None, quiet=True)
    text = f"Self-test {'PASSED' if res['ok'] else 'FAILED'}: {res['checks']} checks" + (f"\nFailed: {res['failed']}" if res["failed"] else "")
    text += f"\nPlan: {res['plan']}\nMetrics: {res['metrics']}"
    out(args, res, text)
    return 0 if res["ok"] else 1


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cleanser", description="AI Lab Confluence Cleanser (on-prem)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--home", help="data folder (default $CLEANSER_HOME or ./cleanser-data)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        sp.add_argument("--home", default=argparse.SUPPRESS, help="data folder")
        return sp

    add("init", cmd_init, "create the data folder, settings.yaml and baselines.yaml")
    add("check", cmd_check, "test Confluence access and the local model (text + vision)")
    sp = add("select", cmd_select, "choose pages for a new run")
    sp.add_argument("--space")
    sp.add_argument("--tree", help="page id: this page and all descendants")
    sp.add_argument("--pages", help="comma-separated page ids")
    sp.add_argument("--cql")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--tools", help="comma list of tag,howto,troubleshoot,images (default all)")
    sp.add_argument("--label", help="short name for the run id")
    sp = add("plan", cmd_plan, "dry run: classify, transform, check and preview (no Confluence writes)")
    sp.add_argument("run_id")
    sp.add_argument("--force", action="store_true", help="re-process pages already cleansed")
    sp = add("show", cmd_show, "show a run's plan")
    sp.add_argument("run_id")
    add("runs", cmd_runs, "list runs")
    sp = add("apply-tags", cmd_apply_tags, "label tacit pages ai-ingest-exclude (label-only)")
    sp.add_argument("run_id")
    sp.add_argument("--pages")
    sp.add_argument("--yes", action="store_true")
    sp = add("propose", cmd_propose, "create [PROPOSED] review pages")
    sp.add_argument("run_id")
    sp.add_argument("--pages")
    sp.add_argument("--yes", action="store_true")
    add("reviews", cmd_reviews, "list proposals awaiting review")
    sp = add("sync-reviews", cmd_sync, "act on ai-approve / ai-reject labels added by reviewers")
    sp.add_argument("--yes", action="store_true")
    sp = add("approve", cmd_approve, "approve a proposal (archive, then update original in place)")
    sp.add_argument("page_id")
    sp.add_argument("--reviewer", required=True)
    sp.add_argument("--yes", action="store_true")
    sp = add("reject", cmd_reject, "reject a proposal")
    sp.add_argument("page_id")
    sp.add_argument("--reason", required=True)
    sp.add_argument("--reviewer", required=True)
    sp.add_argument("--yes", action="store_true")
    sp = add("untag", cmd_untag, "remove ai-ingest-exclude from a page")
    sp.add_argument("page_id")
    sp.add_argument("--yes", action="store_true")
    add("metrics", cmd_metrics, "compute value/usage metrics; writes metrics/*.md|csv|json")
    sp = add("export", cmd_export, "write the Markdown + YAML export store")
    sp.add_argument("--space")
    sp.add_argument("--pages")
    sp.add_argument("--attachments", action="store_true")
    sp.add_argument("--include-archive", action="store_true")
    sp = add("eval", cmd_eval, "score the local model on a labelled corpus")
    sp.add_argument("--corpus", required=True)
    sp.add_argument("--llm-only", action="store_true", help="bypass heuristics to measure the model alone")
    sp = add("corpus-snapshot", cmd_snapshot, "copy real pages into a local corpus for SME labelling")
    sp.add_argument("--name", required=True)
    sp.add_argument("--space")
    sp.add_argument("--pages")
    sp.add_argument("--limit", type=int)
    sp = add("selftest", cmd_selftest, "end-to-end test with fake Confluence + stub model")
    sp.add_argument("--corpus")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rc = args.fn(args)
    except Exception as exc:  # surface a clean error to operators and agents
        if getattr(args, "json", False):
            print(json.dumps({"status": "error", "error": str(exc)}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
