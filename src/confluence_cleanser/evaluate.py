"""Evaluation harness: run the real local model against a labelled corpus and score it.

Corpora use the same folder format as synthetic_corpus/. Build a local golden set from real pages with
`cleanser corpus-snapshot` and have SMEs fill in expected_type in meta.yaml. Real pages never leave
the host; only the aggregate scores in metrics/eval-*.md need to be shared.
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

import yaml

from .config import Settings
from .confluence.fake import FakeConfluence
from .content.extract import extract
from .llm.client import JSONLLM, LLMError
from .metrics.ledger import Ledger
from .paths import DataPaths
from .tools.classify import classify, decide_action
from .tools.transform import TooLong, transform
from .logutil import now_iso


def run_eval(corpus: Path, s: Settings, llm: JSONLLM, ledger: Ledger, paths: DataPaths, llm_only: bool = False) -> dict:
    fc = FakeConfluence.from_corpus(corpus)
    if llm_only:
        s = s.model_copy(deep=True)
        s.classifier.heuristic_accept = 1.01
    rows = []
    run_id = "eval-" + now_iso().replace(":", "").replace("-", "")[:15]
    for meta_file in sorted(Path(corpus).glob("*/*/meta.yaml")):
        meta = yaml.safe_load(meta_file.read_text(encoding="utf-8"))
        pid = str(meta["id"])
        page = fc.get_page(pid)
        ex = extract(page.body, (), s.images.panel_title)
        row = {"page_id": pid, "title": page.title, "expected_type": meta.get("expected_type")}
        try:
            cr = classify(page, ex, s, llm, run_id)
            row.update(predicted_type=cr.classification.content_type, confidence=round(cr.classification.confidence, 3), method=cr.method)
            row["type_correct"] = row["predicted_type"] == row["expected_type"]
            exp_tacit = row["expected_type"] in s.classifier.tacit_types
            pred_tacit = row["predicted_type"] in s.classifier.tacit_types
            row["exclude_decision"] = {(True, True): "TP", (False, True): "FP", (True, False): "FN", (False, False): "TN"}[(exp_tacit, pred_tacit)]
            action, _ = decide_action(cr.classification, s, {"tag", "howto", "troubleshoot"})
            row["action"] = action
        except LLMError as exc:
            row.update(error=f"classify: {exc}"[:200])
            rows.append(row)
            continue
        golden_file = meta_file.parent / "golden.json"
        exp_tool = {"howto": "howto", "troubleshooting": "troubleshoot"}.get(meta.get("expected_type"))
        if exp_tool:
            try:
                tr = transform(exp_tool, page, ex, s, llm, run_id)
                row.update(fidelity=tr.fidelity.status, coverage=tr.fidelity.coverage, novelty=tr.fidelity.novelty,
                           fidelity_failures=" / ".join(tr.fidelity.failures)[:300])
                if golden_file.exists():
                    g = json.loads(golden_file.read_text(encoding="utf-8"))
                    steps_key = "steps" if exp_tool == "howto" else "resolution_steps"
                    row["golden_steps"] = len(g.get(steps_key, []))
                    row["predicted_steps"] = len(getattr(tr.doc, steps_key))
                    filled = lambda d: {k for k, v in d.items() if v and k not in ("summary", "unplaced")}  # noqa: E731
                    gf, pf = filled(g), filled(tr.doc.model_dump())
                    row["section_agreement"] = round(len(gf & pf) / len(gf | pf), 3) if (gf | pf) else 1.0
            except TooLong as exc:
                row["fidelity"] = f"too_long: {exc}"
            except LLMError as exc:
                row["error"] = f"transform: {exc}"[:200]
        rows.append(row)

    n = len(rows)
    cm = Counter(r.get("exclude_decision") for r in rows)
    tps, fps, fns = cm.get("TP", 0), cm.get("FP", 0), cm.get("FN", 0)
    tr_rows = [r for r in rows if r.get("fidelity")]
    summary = {
        "corpus": str(corpus), "pages": n, "model": getattr(llm, "model_name", "?"),
        "type_accuracy": round(sum(1 for r in rows if r.get("type_correct")) / n, 3) if n else None,
        "exclude_precision": round(tps / (tps + fps), 3) if tps + fps else None,
        "exclude_recall": round(tps / (tps + fns), 3) if tps + fns else None,
        "false_excludes": fps,
        "transformations": len(tr_rows),
        "fidelity": dict(Counter(r["fidelity"] for r in tr_rows)),
        "avg_section_agreement": round(sum(r["section_agreement"] for r in rows if "section_agreement" in r)
                                       / max(1, sum(1 for r in rows if "section_agreement" in r)), 3),
        "errors": sum(1 for r in rows if r.get("error")),
        "confusion": dict(Counter((r.get("expected_type"), r.get("predicted_type")) for r in rows if not r.get("type_correct"))),
    }
    out = paths.metrics_dir
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{run_id}"
    with stem.with_suffix(".csv").open("w", newline="", encoding="utf-8") as fh:
        cols = list(dict.fromkeys(k for r in rows for k in r))
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    md = [f"# Evaluation {run_id}", "", *[f"- **{k}**: {v}" for k, v in summary.items()], "",
          "| Page | Expected | Predicted | Conf | Method | Fidelity | Steps (golden/pred) | Section agreement |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['page_id']} {r['title'][:40]} | {r.get('expected_type')} | {r.get('predicted_type')} | {r.get('confidence')} | "
                  f"{r.get('method')} | {r.get('fidelity', '')} | {r.get('golden_steps', '')}/{r.get('predicted_steps', '')} | {r.get('section_agreement', '')} |")
    stem.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    summary["report"] = str(stem.with_suffix(".md"))
    return summary


def corpus_snapshot(client, page_ids: list[str], out_dir: Path, s: Settings) -> list[Path]:
    """Copy real pages into a local corpus folder for SME labelling. Stays on this host."""
    written = []
    for pid in page_ids:
        page = client.get_page(pid)
        folder = out_dir / page.space_key / f"p{page.id}"
        (folder / "attachments").mkdir(parents=True, exist_ok=True)
        (folder / "page.xml").write_text(page.body, encoding="utf-8")
        meta = {"id": int(page.id) if page.id.isdigit() else page.id, "title": page.title, "labels": page.labels,
                "creator": page.creator_username or "unknown", "expected_type": "FILL_IN", "expected_domain": "FILL_IN",
                "notes": "SME: set expected_type to one of the content types in prompts/classify.md"}
        (folder / "meta.yaml").write_text(yaml.safe_dump(meta, sort_keys=False), encoding="utf-8")
        for a in client.list_attachments(page.id):
            if a.media_type.startswith("image/") and a.size < s.images.max_bytes:
                (folder / "attachments" / a.title).write_bytes(client.download_attachment(a))
        written.append(folder)
    return written
