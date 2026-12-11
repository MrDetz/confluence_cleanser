"""Operator workflow. Humans choose what to process; nothing is written to Confluence without an
explicit command.

  select  -> plan (dry run: classify, transform, check, preview; no Confluence writes)
          -> apply-tags (label-only: ai-ingest-exclude on tacit pages)
          -> propose (create [PROPOSED] child pages for review)
          -> approve / reject (by CLI, or by reviewers adding ai-approve / ai-reject labels + `sync-reviews`)
             approve = archive copy -> verify -> update original in place -> labels -> remove proposed page
"""
from __future__ import annotations

import csv
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .. import logutil
from ..config import Settings
from ..confluence.models import ConfluenceError, Page
from ..content import storage as st
from ..content.extract import extract, to_markdown
from ..content.render import macro, user_mention
from ..llm.client import JSONLLM, LLMError
from ..metrics.ledger import Ledger
from ..paths import DataPaths
from ..templates.pages import RenderContext, finalize_archive_link
from ..tools.classify import classify, decide_action
from ..tools.images import describe_images
from ..tools.transform import TooLong, render, transform
from .archive import archive_page
from .owners import ActiveUsers, resolve_owner

ALL_TOOLS = ("tag", "howto", "troubleshoot", "images")
REJECT_REASONS = ("content-loss", "invented-content", "wrong-type", "formatting", "other")


class WorkflowError(RuntimeError):
    pass


@dataclass
class PlanRow:
    page_id: str
    space: str = ""
    title: str = ""
    url: str = ""
    status: str = ""  # ready | blocked | skip | error
    action: str = ""  # exclude | howto | troubleshoot | none | needs_human
    note: str = ""
    content_type: str = ""
    domain: str = ""
    confidence: float = 0.0
    method: str = ""
    source_hash: str = ""
    fidelity: str = ""
    fidelity_notes: list[str] = field(default_factory=list)
    missing_sections: list[str] = field(default_factory=list)
    images_described: int = 0
    images_sensitive: int = 0
    owner: str = ""
    owner_fallback: bool = False
    owner_reason: str = ""
    done: str = ""  # what was later written: tagged | proposed | ...


def _now() -> datetime:
    return datetime.now()


def strip_review_notes(body: str, notes_title: str) -> str:
    root = st.parse(body)
    target = notes_title.strip().lower()
    for el in list(root.iter(st.AC + "structured-macro")):
        if (st.macro_param(el, "title") or "").strip().lower() == target:
            parent = el.getparent()
            tail = el.tail or ""
            prev = el.getprevious()
            if prev is not None:
                prev.tail = (prev.tail or "") + tail
            else:
                parent.text = (parent.text or "") + tail
            parent.remove(el)
    return st.inner_xml(root)


class Engine:
    def __init__(self, settings: Settings, client, llm: JSONLLM | None, ledger: Ledger, paths: DataPaths, clock=_now):
        self.s = settings
        self.client = client
        self.llm = llm
        self.ledger = ledger
        self.paths = paths
        self.clock = clock
        self._active: ActiveUsers | None = None

    @property
    def active(self) -> ActiveUsers:
        if self._active is None:
            self._active = ActiveUsers(self.client, self.s)
        return self._active

    # ================================================================== helpers
    def _rows(self, run_id: str) -> list[PlanRow]:
        f = self.paths.run_dir(run_id) / "plan.json"
        if not f.exists():
            raise WorkflowError(f"run {run_id} has no plan yet - run `cleanser plan {run_id}` first")
        return [PlanRow(**r) for r in json.loads(f.read_text(encoding="utf-8"))]

    def _save_rows(self, run_id: str, rows: list[PlanRow]) -> None:
        d = self.paths.run_dir(run_id)
        (d / "plan.json").write_text(json.dumps([asdict(r) for r in rows], indent=2), encoding="utf-8")
        with (d / "plan.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            cols = ["page_id", "space", "title", "status", "action", "content_type", "confidence", "method", "fidelity",
                    "missing_sections", "images_described", "images_sensitive", "owner", "owner_fallback", "note", "done", "url"]
            w.writerow(cols)
            for r in rows:
                rd = asdict(r)
                rd["missing_sections"] = "; ".join(r.missing_sections)
                w.writerow([rd[c] for c in cols])
        (d / "plan.md").write_text(self._plan_md(run_id, rows), encoding="utf-8")

    def _plan_md(self, run_id: str, rows: list[PlanRow]) -> str:
        from collections import Counter

        by_action = Counter(r.action for r in rows)
        by_status = Counter(r.status for r in rows)
        lines = [f"# Run {run_id} - plan (dry run)", "",
                 "Nothing in this plan has been written to Confluence unless the **Done** column says so.", "",
                 f"Pages: {len(rows)} | by action: {dict(by_action)} | by status: {dict(by_status)}", "",
                 "| Page | Title | Type (conf, method) | Action | Status | Fidelity | Missing | Images | Owner | Done | Note |",
                 "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            owner = r.owner + (" (fallback)" if r.owner_fallback else "")
            img = f"{r.images_described}" + (f" ({r.images_sensitive} sensitive)" if r.images_sensitive else "")
            note = (r.note + (" " + " / ".join(r.fidelity_notes[:2]) if r.fidelity_notes else "")).replace("|", "/")
            lines.append(f"| {r.page_id} | {r.title.replace('|', '/')} | {r.content_type} ({r.confidence:.2f}, {r.method}) | "
                         f"{r.action} | {r.status} | {r.fidelity} | {len(r.missing_sections)} | {img} | {owner} | {r.done} | {note[:160]} |")
        lines += ["", "Per-page previews: `pages/<page-id>/proposed.md` (readable) and `proposed.storage.xml` (exact body)."]
        return "\n".join(lines) + "\n"

    def _report(self, run_id: str | None, line: str) -> None:
        if not run_id:
            run_id = "_adhoc"
        d = self.paths.run_dir(run_id)
        d.mkdir(parents=True, exist_ok=True)
        with (d / "run_report.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- {logutil.now_iso()} {line}\n")

    def _is_system_page(self, page: Page) -> bool:
        lbl = set(page.labels)
        return (
            self.s.labels.archive in lbl
            or page.title == self.s.archive.root_title
            or page.title.startswith(self.s.review.proposed_prefix)
            or page.title.startswith(self.s.archive.container_prefix)
            or page.title.startswith("[ARCHIVE")
        )

    # ================================================================== select
    def select(self, *, space: str | None = None, tree: str | None = None, pages: list[str] | None = None,
               cql: str | None = None, limit: int | None = None, tools: list[str] | None = None, label: str = "") -> str:
        tools = list(tools or ALL_TOOLS)
        bad = set(tools) - set(ALL_TOOLS)
        if bad:
            raise WorkflowError(f"unknown tools {bad}; choose from {ALL_TOOLS}")
        ids: list[str] = []
        if pages:
            ids += [str(p) for p in pages]
        if tree:
            ids += [str(tree)] + self.client.descendant_ids(tree)
        if space:
            ids += self.client.space_page_ids(space)
        if cql:
            ids += self.client.cql_page_ids(cql)
        seen: set[str] = set()
        ids = [i for i in ids if not (i in seen or seen.add(i))]
        if limit:
            ids = ids[:limit]
        if not ids:
            raise WorkflowError("selection is empty")
        stamp = self.clock().strftime("%Y%m%d-%H%M%S")
        run_id = f"{stamp}-{(label or space or 'sel').replace(' ', '_')[:20]}"
        d = self.paths.run_dir(run_id)
        d.mkdir(parents=True, exist_ok=True)
        selection = {"space": space, "tree": tree, "pages": pages, "cql": cql, "limit": limit, "tools": tools, "page_ids": ids}
        (d / "selection.json").write_text(json.dumps(selection, indent=2), encoding="utf-8")
        self.ledger.start_run(run_id, self.s.operator, selection, tools)
        self.ledger.event(run_id, None, "workflow", "selected", "success", pages=len(ids), tools=tools)
        logutil.info("run created", run_id=run_id, pages=len(ids), tools=",".join(tools))
        return run_id

    # ================================================================== plan (dry run)
    def plan(self, run_id: str, force: bool = False) -> list[PlanRow]:
        sel = json.loads((self.paths.run_dir(run_id) / "selection.json").read_text(encoding="utf-8"))
        tools = set(sel["tools"])
        rows = []
        for pid in sel["page_ids"]:
            try:
                rows.append(self._plan_page(run_id, str(pid), tools, force))
            except Exception as exc:  # one bad page must not stop the run
                logutil.error("plan failed", page_id=pid, error=str(exc))
                self.ledger.event(run_id, str(pid), "workflow", "plan", "error", error=str(exc)[:500])
                rows.append(PlanRow(page_id=str(pid), status="error", note=str(exc)[:300]))
        self._save_rows(run_id, rows)
        self.ledger.set_run_status(run_id, "planned")
        return rows

    def _plan_page(self, run_id: str, pid: str, tools: set[str], force: bool) -> PlanRow:
        page = self.client.get_page(pid)
        row = PlanRow(page_id=pid, space=page.space_key, title=page.title, url=page.url or "")
        if self._is_system_page(page):
            row.status, row.action, row.note = "skip", "none", "archive/proposed/system page"
            return row
        h = st.content_hash(page.body)
        row.source_hash = h
        state = self.ledger.page(pid) or {}
        if state.get("status") == "proposed":
            row.status, row.action, row.note = "skip", "none", "a proposal for this page is awaiting review"
            return row
        if state.get("cleansed_hash") == h and not force:
            row.status, row.action, row.note = "skip", "none", "already cleansed and unchanged since"
            return row

        pdir = self.paths.page_dir(run_id, pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "source.storage.xml").write_text(page.body, encoding="utf-8")
        ex = extract(page.body, (self.s.review.notes_title,), self.s.images.panel_title)
        (pdir / "view.md").write_text(ex.text, encoding="utf-8")

        try:
            cr = classify(page, ex, self.s, self.llm, run_id)
        except LLMError as exc:
            self.ledger.event(run_id, pid, "classifier", "classified", "fail", space_key=page.space_key, error=str(exc)[:300])
            row.status, row.action, row.note = "error", "needs_human", f"classification failed: {exc}"[:300]
            return row
        c = cr.classification
        row.content_type, row.domain, row.confidence, row.method = c.content_type, c.domain, round(c.confidence, 3), cr.method
        self.ledger.event(run_id, pid, "classifier", "classified", "success", space_key=page.space_key, duration_ms=cr.duration_ms,
                          content_type=c.content_type, confidence=c.confidence, method=cr.method)
        (pdir / "classification.json").write_text(json.dumps({**c.model_dump(), "method": cr.method, "heuristic_scores": cr.heuristic_scores}, indent=2))
        action, note = decide_action(c, self.s, tools)
        row.action, row.note = action, note
        self.ledger.upsert_page(pid, space_key=page.space_key, title=page.title, url=page.url, source_hash=h,
                                source_version=page.version, content_type=c.content_type, domain=c.domain,
                                classify_confidence=c.confidence, classify_method=cr.method, action=action,
                                status="planned", last_run_id=run_id)

        if action == "exclude":
            if self.s.labels.exclude in page.labels:
                row.status, row.action, row.note = "skip", "none", "already labelled ai-ingest-exclude"
            else:
                row.status = "ready"
            return row
        if action not in ("howto", "troubleshoot"):
            row.status = "skip" if action == "none" else "blocked"
            return row
        if self.llm is None:
            row.status, row.note = "blocked", "no LLM configured"
            return row

        owner = resolve_owner(page, ex, self.s, self.active)
        row.owner, row.owner_fallback, row.owner_reason = owner.text, owner.is_fallback, owner.reason
        try:
            tr = transform(action, page, ex, self.s, self.llm, run_id)
        except TooLong as exc:
            row.status, row.action, row.note = "blocked", "needs_human", str(exc)
            self.ledger.event(run_id, pid, action, "transformed", "skip", space_key=page.space_key, reason="too_long")
            return row
        except LLMError as exc:
            row.status, row.note = "error", f"LLM failed: {exc}"[:300]
            self.ledger.event(run_id, pid, action, "transformed", "fail", space_key=page.space_key, error=str(exc)[:300])
            return row
        (pdir / "llm_output.json").write_text(tr.doc.model_dump_json(indent=2), encoding="utf-8")

        date = self.clock().strftime("%Y-%m-%d")
        images = None
        if "images" in tools:
            images = describe_images(self.client, page, ex, self.s, self.llm, run_id, date)
            for o in images.outcomes:
                self.ledger.event(run_id, pid, "image_describer", "described", {"described": "success", "skipped": "skip"}.get(o.status, "fail"),
                                  space_key=page.space_key, duration_ms=o.duration_ms, file=o.filename, note=o.note,
                                  sensitive=o.sensitive, redactions=o.redactions)
            (pdir / "images.json").write_text(json.dumps([asdict(o) for o in images.outcomes], indent=2))
            row.images_described, row.images_sensitive = images.described, images.sensitive

        ctx = RenderContext(page_id=pid, title=page.title, owner_xml=owner.xml, date=date,
                            pipeline_version=self.s.pipeline_version, cleansing_id=f"{run_id}/{h[:12]}",
                            review_cycle=self.s.owners.review_cycle, image_panels=images.panels if images else {},
                            sensitive_images=images.sensitive if images else 0)
        rr = render(action, tr.doc, ex, ctx)
        rep = tr.fidelity
        unused = set(ex.frozen) - set(rr.tokens_used)
        if unused:
            rep.fail(f"renderer did not place: {sorted(unused)}")
        if not st.is_well_formed(rr.body):
            rep.fail("rendered body is not well-formed XHTML")
        row.fidelity = rep.status
        row.fidelity_notes = rep.failures + rep.warnings
        row.missing_sections = rr.missing_sections
        row.status = "blocked" if rep.status == "fail" else "ready"
        if rep.status == "fail":
            row.note = "fidelity check failed - not proposable; see fidelity.json"

        (pdir / "fidelity.json").write_text(json.dumps(rep.to_dict(), indent=2), encoding="utf-8")
        (pdir / "proposed.storage.xml").write_text(rr.body, encoding="utf-8")
        preview = extract(rr.body, (), self.s.images.panel_title)
        (pdir / "proposed.md").write_text(f"# {page.title}\n\n" + to_markdown(preview), encoding="utf-8")
        self.ledger.event(run_id, pid, action, "transformed", "fail" if rep.status == "fail" else "success",
                          space_key=page.space_key, duration_ms=tr.duration_ms, fidelity=rep.status,
                          coverage=rep.coverage, novelty=rep.novelty, missing_sections=len(rr.missing_sections),
                          failures=rep.failures[:5])
        self.ledger.upsert_page(pid, owner=owner.text, owner_is_fallback=int(owner.is_fallback),
                                missing_sections=len(rr.missing_sections), sensitive_images=row.images_sensitive)
        return row

    # ================================================================== apply tags (label only)
    def apply_tags(self, run_id: str, page_ids: list[str] | None = None) -> list[PlanRow]:
        rows = self._rows(run_id)
        done = []
        for r in rows:
            if r.action != "exclude" or r.status != "ready" or r.done or (page_ids and r.page_id not in page_ids):
                continue
            try:
                self.client.add_labels(r.page_id, [self.s.labels.exclude])
                r.done = "tagged"
                self.ledger.upsert_page(r.page_id, excluded=1, status="tagged")
                self.ledger.event(run_id, r.page_id, "tacit_tagger", "tagged", "success", space_key=r.space, content_type=r.content_type)
                self._report(run_id, f"tagged {r.page_id} '{r.title}' with {self.s.labels.exclude}")
                done.append(r)
            except ConfluenceError as exc:
                r.note = f"tagging failed: {exc}"[:300]
                self.ledger.event(run_id, r.page_id, "tacit_tagger", "tagged", "fail", space_key=r.space, error=str(exc)[:300])
        self._save_rows(run_id, rows)
        return done

    def untag(self, page_id: str) -> None:
        self.client.remove_label(page_id, self.s.labels.exclude)
        self.ledger.upsert_page(page_id, excluded=0, status="untagged")
        self.ledger.event(None, page_id, "tacit_tagger", "untagged", "success")
        self._report(None, f"removed {self.s.labels.exclude} from {page_id}")

    # ================================================================== propose
    def _review_notes(self, r: PlanRow) -> str:
        L = self.s.labels
        items = [f"<li>Template applied: <strong>{'How-To' if r.action == 'howto' else 'Troubleshooting'}</strong> "
                 f"(classified as {st.esc(r.content_type)}, confidence {r.confidence:.2f}).</li>",
                 f"<li>Automated fidelity check: <strong>{st.esc(r.fidelity)}</strong>."
                 + ("".join(f" {st.esc(n)}." for n in r.fidelity_notes[:4])) + "</li>"]
        if r.missing_sections:
            items.append(f"<li>Sections the original page did not cover (marked MISSING below): {st.esc(', '.join(r.missing_sections))}.</li>")
        if r.images_described:
            items.append(f"<li>{r.images_described} image description(s) were generated by AI and need checking.</li>")
        if r.images_sensitive:
            items.append(f"<li><strong>{r.images_sensitive} image(s) appear to contain sensitive data</strong> (redacted in the description). "
                         "Consider whether the screenshot itself should be replaced.</li>")
        if r.owner_fallback:
            items.append(f"<li>Owner set to <strong>{st.esc(self.s.owners.fallback_owner)}</strong>: {st.esc(r.owner_reason)}.</li>")
        reviewers = ""
        if not r.owner_fallback and r.owner:
            reviewers = user_mention(username=r.owner)
        elif self.s.owners.steward_usernames:
            reviewers = " ".join(user_mention(username=u) for u in self.s.owners.steward_usernames)
        how = (f"<p><strong>How to review:</strong> read this page and edit it directly if anything is wrong. Your edits are kept. "
               f"When it is correct, add the label <code>{st.esc(L.approve_signal)}</code> to <em>this</em> page. "
               f"To reject it, add <code>{st.esc(L.reject_signal)}</code> (optionally with a reason: "
               + ", ".join(f"<code>{st.esc(L.reject_signal)}-{x}</code>" for x in REJECT_REASONS)
               + "). On approval the original is backed up to the AI Archive, updated in place, and this page is removed. "
               "This panel is removed automatically.</p>")
        body = (f"<p>Reviewer: {reviewers}</p>" if reviewers else "") + f"<ul>{''.join(items)}</ul>" + how
        return macro("note", body, {"title": self.s.review.notes_title})

    def propose(self, run_id: str, page_ids: list[str] | None = None) -> list[PlanRow]:
        rows = self._rows(run_id)
        done = []
        for r in rows:
            if r.action not in ("howto", "troubleshoot") or r.status != "ready" or r.done or (page_ids and r.page_id not in page_ids):
                continue
            try:
                page = self.client.get_page(r.page_id)
                if st.content_hash(page.body) != r.source_hash:
                    r.note = "original changed since plan - re-run plan"
                    self.ledger.event(run_id, r.page_id, r.action, "proposed", "skip", space_key=r.space, reason="changed_since_plan")
                    continue
                final = (self.paths.page_dir(run_id, r.page_id) / "proposed.storage.xml").read_text(encoding="utf-8")
                title = f"{self.s.review.proposed_prefix} {page.title}"
                title = title if len(title) <= 255 else title[:252] + "..."
                prop_id = self.client.create_page(page.space_key, title, self._review_notes(r) + final, page.id)
                self.client.add_labels(prop_id, [self.s.labels.exclude, self.s.labels.review_pending])
                self.client.add_labels(page.id, [self.s.labels.review_pending])
                created = self.client.get_page(prop_id)
                self.ledger.upsert_page(r.page_id, status="proposed", proposed_page_id=prop_id, proposed_hash=st.content_hash(created.body),
                                        last_run_id=run_id, archive_page_id=None)
                self.ledger.open_review(r.page_id, run_id, r.action, r.space)
                self.ledger.event(run_id, r.page_id, r.action, "proposed", "success", space_key=r.space, proposed_page_id=prop_id)
                self._report(run_id, f"proposed {r.page_id} '{r.title}' -> review page {prop_id}")
                r.done = "proposed"
                done.append(r)
            except ConfluenceError as exc:
                r.note = f"propose failed: {exc}"[:300]
                self.ledger.event(run_id, r.page_id, r.action, "proposed", "fail", space_key=r.space, error=str(exc)[:300])
        self._save_rows(run_id, rows)
        return done

    # ================================================================== reviews
    def pending_reviews(self) -> list[dict]:
        return self.ledger.pages_with_status("proposed")

    def approve(self, page_id: str, reviewer: str, via: str = "cli") -> dict:
        state = self.ledger.page(page_id)
        if not state or state["status"] != "proposed":
            raise WorkflowError(f"page {page_id} has no pending proposal")
        run_id = state["last_run_id"]
        t0 = time.monotonic()
        page = self.client.get_page(page_id)
        if st.content_hash(page.body) != state["source_hash"]:
            self.ledger.event(run_id, page_id, state["action"], "approved", "fail", space_key=page.space_key, reason="original_changed")
            raise WorkflowError("the original page changed after the proposal was made; reject this proposal and re-plan")
        proposed = self.client.get_page(state["proposed_page_id"])
        edited = st.content_hash(proposed.body) != state["proposed_hash"]
        final = strip_review_notes(proposed.body, self.s.review.notes_title)

        # 1. archive (resumable: reuse an archive made by an earlier, interrupted approval)
        if state.get("archive_page_id"):
            archive_id = state["archive_page_id"]
            archive_title = self.client.get_page(archive_id).title
        else:
            ar = archive_page(self.client, page, self.s, self.clock())
            archive_id, archive_title = ar.archive_id, ar.archive_title
            self.ledger.upsert_page(page_id, archive_page_id=archive_id)
            self.ledger.event(run_id, page_id, "archive", "archived", "success", space_key=page.space_key, archive_page_id=archive_id,
                              attachments=ar.attachments_copied, restricted=ar.restricted, warnings=ar.warnings)
            for w in ar.warnings:
                self._report(run_id, f"WARNING archive {archive_id}: {w}")

        # 2. update the original in place (same page ID, so links and history are preserved)
        final = finalize_archive_link(final, archive_title)
        msg = f"AI Lab cleansing ({run_id}) approved by {reviewer}; backup: {archive_title}"
        self.client.update_page(page.id, page.title, final, page.version, msg)
        updated = self.client.get_page(page.id)

        # 3. labels
        L = self.s.labels
        self.client.remove_label(page.id, L.review_pending)
        add = [L.reviewed, L.howto if state["action"] == "howto" else L.troubleshoot]
        n_images = updated.body.count(f">{self.s.images.panel_title}<")
        if n_images:
            add.append(L.image_described)
        self.client.add_labels(page.id, add)

        # 4. remove the temporary proposal page
        try:
            self.client.delete_page(proposed.id)
        except ConfluenceError as exc:
            self._report(run_id, f"WARNING could not remove proposal page {proposed.id}: {exc}")

        self.ledger.upsert_page(page_id, status="applied", cleansed_hash=st.content_hash(updated.body), cleansed_version=updated.version,
                                cleansed_at=logutil.now_iso(), images_described=n_images, source_hash=st.content_hash(updated.body))
        self.ledger.close_review(page_id, "approved", reviewer, edited)
        self.ledger.event(run_id, page_id, state["action"], "approved", "success", space_key=page.space_key, reviewer=reviewer,
                          via=via, edited=edited, duration_ms=int((time.monotonic() - t0) * 1000))
        self.ledger.event(run_id, page_id, state["action"], "applied", "success", space_key=page.space_key, version=updated.version)
        self._report(run_id, f"approved {page_id} '{page.title}' by {reviewer} ({'with edits' if edited else 'no edits'}); archive {archive_id}")
        try:
            from ..export.store import export_page

            export_page(self.client, page_id, self.s, self.paths, self.ledger)
        except Exception as exc:  # export problems must never undo an approval
            logutil.warn("export after approval failed", page_id=page_id, error=str(exc))
        return {"page_id": page_id, "archive_page_id": archive_id, "edited": edited, "version": updated.version}

    def reject(self, page_id: str, reason: str, reviewer: str, via: str = "cli") -> None:
        state = self.ledger.page(page_id)
        if not state or state["status"] != "proposed":
            raise WorkflowError(f"page {page_id} has no pending proposal")
        try:
            self.client.remove_label(page_id, self.s.labels.review_pending)
        except ConfluenceError:
            pass
        if state.get("proposed_page_id"):
            try:
                self.client.delete_page(state["proposed_page_id"])
            except ConfluenceError:
                pass
        self.ledger.upsert_page(page_id, status="rejected")
        self.ledger.close_review(page_id, "rejected", reviewer, False, reason)
        self.ledger.event(state["last_run_id"], page_id, state["action"], "rejected", "success", space_key=state["space_key"],
                          reviewer=reviewer, via=via, reason=reason)
        self._report(state["last_run_id"], f"rejected {page_id} by {reviewer}: {reason}")

    def sync_reviews(self) -> dict:
        """Act on ai-approve / ai-reject labels that reviewers added to [PROPOSED] pages."""
        L = self.s.labels
        out = {"approved": [], "rejected": [], "pending": [], "errors": []}
        for state in self.pending_reviews():
            pid = state["page_id"]
            try:
                try:
                    proposed = self.client.get_page(state["proposed_page_id"])
                except ConfluenceError as exc:
                    if exc.status == 404:
                        self.reject(pid, "proposal page deleted by a user", "unknown", via="sync")
                        out["rejected"].append(pid)
                        continue
                    raise
                labels = set(proposed.labels)
                reviewer = proposed.last_modifier or "confluence-label"
                if L.approve_signal in labels:
                    self.approve(pid, reviewer, via="label")
                    out["approved"].append(pid)
                elif any(lb == L.reject_signal or lb.startswith(L.reject_signal + "-") for lb in labels):
                    reasons = [lb[len(L.reject_signal) + 1:] for lb in labels if lb.startswith(L.reject_signal + "-")]
                    self.reject(pid, ",".join(reasons) or "unspecified", reviewer, via="label")
                    out["rejected"].append(pid)
                else:
                    out["pending"].append(pid)
            except (WorkflowError, ConfluenceError) as exc:
                out["errors"].append({"page_id": pid, "error": str(exc)[:300]})
        return out
