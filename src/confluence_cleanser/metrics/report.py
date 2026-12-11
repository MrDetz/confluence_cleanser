"""Management metrics computed entirely from the local ledger. Outputs Markdown + CSV + JSON."""
from __future__ import annotations

import csv
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import yaml

from ..metrics.ledger import Ledger
from ..paths import DataPaths

TOOLS = ["classifier", "tacit_tagger", "howto", "troubleshoot", "image_describer", "archive", "export"]
# The event that represents one run of each tool (other events are workflow steps, reported separately)
PRIMARY_EVENT = {"classifier": "classified", "tacit_tagger": "tagged", "howto": "transformed", "troubleshoot": "transformed",
                 "image_describer": "described", "archive": "archived", "export": "exported"}


def load_baselines(paths: DataPaths) -> dict:
    f = paths.baselines_file
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text((Path(__file__).parent.parent / "resources" / "baselines.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return yaml.safe_load(f.read_text(encoding="utf-8"))


def _pct(values: list[int], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def compute(ledger: Ledger, baselines: dict) -> dict:
    ev = ledger.query("SELECT * FROM events")
    calls = ledger.query("SELECT * FROM llm_calls")
    reviews = ledger.query("SELECT * FROM reviews")
    pages = ledger.query("SELECT * FROM pages")
    runs = ledger.runs()
    for e in ev:
        e["d"] = json.loads(e["detail"]) if e.get("detail") else {}

    def count(tool=None, event=None, status=None, distinct_pages=False):
        sel = [e for e in ev if (tool is None or e["tool"] == tool) and (event is None or e["event"] == event)
               and (status is None or e["status"] == status)]
        return len({e["page_id"] for e in sel}) if distinct_pages else len(sel)

    # ---------------------------------------------------------------- usage / tools
    usage = {
        "runs": len(runs),
        "operators": len({r["operator"] for r in runs}),
        "pages_selected": sum(e["d"].get("pages", 0) for e in ev if e["event"] == "selected"),
        "distinct_pages_processed": count("classifier", "classified", distinct_pages=True),
        "first_activity": min((e["ts"] for e in ev), default=None),
        "last_activity": max((e["ts"] for e in ev), default=None),
    }
    tool_rows = []
    for t in TOOLS:
        sel = [e for e in ev if e["tool"] == t and e["event"] == PRIMARY_EVENT[t]]
        if not sel:
            continue
        st = Counter(e["status"] for e in sel)
        durations = [e["duration_ms"] for e in sel if e["duration_ms"] is not None]
        tool_rows.append({
            "tool": t, "invocations": len(sel), "success": st.get("success", 0), "fail": st.get("fail", 0),
            "skipped": st.get("skip", 0), "errors": st.get("error", 0),
            "success_rate": _rate(st.get("success", 0), len(sel) - st.get("skip", 0)),
            "avg_duration_ms": round(statistics.mean(durations), 1) if durations else None,
            "p95_duration_ms": _pct(durations, 0.95),
        })

    # ---------------------------------------------------------------- LLM
    lat = [c["latency_ms"] for c in calls if c["latency_ms"] is not None]
    cs = Counter(c["status"] for c in calls)
    first_attempts = [c for c in calls if c["attempt"] == 1]
    llm = {
        "calls": len(calls),
        "success": cs.get("success", 0),
        "invalid_output": cs.get("invalid_output", 0),
        "errors": cs.get("error", 0),
        "success_rate": _rate(cs.get("success", 0), len(calls)),
        "first_try_valid_rate": _rate(sum(1 for c in first_attempts if c["status"] == "success"), len(first_attempts)),
        "retry_share": _rate(sum(1 for c in calls if (c["attempt"] or 1) > 1), len(calls)),
        "avg_latency_ms": round(statistics.mean(lat), 1) if lat else None,
        "p50_latency_ms": _pct(lat, 0.5),
        "p95_latency_ms": _pct(lat, 0.95),
        "prompt_tokens": sum(c["prompt_tokens"] or 0 for c in calls),
        "completion_tokens": sum(c["completion_tokens"] or 0 for c in calls),
        "gpu_busy_hours": round(sum(lat) / 3_600_000, 3),
        "calls_by_tool": dict(Counter(c["tool"] for c in calls)),
        "calls_by_model": dict(Counter(c["model"] for c in calls)),
    }

    # ---------------------------------------------------------------- classification
    cls_ev = [e for e in ev if e["event"] == "classified" and e["status"] == "success"]
    classification = {
        "classified": len(cls_ev),
        "by_type": dict(Counter(e["d"].get("content_type") for e in cls_ev)),
        "by_method": dict(Counter(e["d"].get("method") for e in cls_ev)),
        "heuristic_share": _rate(sum(1 for e in cls_ev if e["d"].get("method") == "heuristic"), len(cls_ev)),
        "avg_confidence": round(statistics.mean(e["d"].get("confidence", 0) for e in cls_ev), 3) if cls_ev else None,
        "needs_human": sum(1 for p in pages if p["action"] == "needs_human"),
    }

    # ---------------------------------------------------------------- quality
    tr = [e for e in ev if e["event"] == "transformed" and e["status"] != "skip"]
    fid = Counter(e["d"].get("fidelity") for e in tr if e["d"].get("fidelity"))
    reasons = Counter()
    for e in tr:
        for f in e["d"].get("failures", []) or []:
            reasons[f.split(":")[0]] += 1
    decided = [r for r in reviews if r["decision"] in ("approved", "rejected")]
    approved = [r for r in decided if r["decision"] == "approved"]
    turnaround = []
    for r in decided:
        try:
            turnaround.append((datetime.fromisoformat(r["decided_at"]) - datetime.fromisoformat(r["proposed_at"])).total_seconds() / 3600)
        except (TypeError, ValueError):
            pass
    quality = {
        "transformations": len(tr),
        "fidelity": dict(fid),
        "fidelity_pass_rate": _rate(fid.get("pass", 0) + fid.get("warn", 0), sum(fid.values())),
        "top_fidelity_failures": dict(reasons.most_common(5)),
        "proposed": len(reviews),
        "approved": len(approved),
        "approved_no_edits": sum(1 for r in approved if not r["edited"]),
        "approved_with_edits": sum(1 for r in approved if r["edited"]),
        "rejected": sum(1 for r in decided if r["decision"] == "rejected"),
        "pending_review": sum(1 for r in reviews if r["decision"] == "pending"),
        "first_pass_approval_rate": _rate(sum(1 for r in approved if not r["edited"]), len(decided)),
        "approval_rate": _rate(len(approved), len(decided)),
        "rejection_reasons": dict(Counter(r["reason"] for r in decided if r["decision"] == "rejected")),
        "median_review_turnaround_hours": round(statistics.median(turnaround), 1) if turnaround else None,
    }

    # ---------------------------------------------------------------- knowledge outcomes
    applied = [p for p in pages if p["status"] == "applied"]
    knowledge = {
        "pages_excluded_from_ai": sum(1 for p in pages if p["excluded"]),
        "howto_standardized": sum(1 for p in applied if p["action"] == "howto"),
        "troubleshoot_standardized": sum(1 for p in applied if p["action"] == "troubleshoot"),
        "images_described_live": sum(p["images_described"] or 0 for p in applied),
        "images_described_total_generated": count("image_describer", "described", "success"),
        "sensitive_images_flagged": sum(1 for e in ev if e["tool"] == "image_describer" and e["d"].get("sensitive")),
        "missing_sections_flagged": sum(p["missing_sections"] or 0 for p in applied),
        "orphaned_pages_assigned_to_steward": sum(1 for p in applied if p["owner_is_fallback"]),
        "archive_copies": count("archive", "archived", "success"),
        "pages_exported": count("export", "exported", "success", distinct_pages=True),
    }

    # ---------------------------------------------------------------- value
    mm = baselines.get("minutes_manual", {})
    mr = baselines.get("minutes_human_review", {})
    rate = float(baselines.get("loaded_hourly_rate", 0))
    value_rows = [
        ("Page triage (type + AI ingest decision)", usage["distinct_pages_processed"], mm.get("triage_page", 0)),
        ("Exclude labels applied", knowledge["pages_excluded_from_ai"], mm.get("apply_exclude_label", 0)),
        ("How-To pages restructured", knowledge["howto_standardized"], mm.get("howto_restructure", 0)),
        ("Troubleshooting pages restructured", knowledge["troubleshoot_standardized"], mm.get("troubleshoot_restructure", 0)),
        ("Image descriptions written", knowledge["images_described_live"], mm.get("image_description", 0)),
        ("Page metadata filled", len(applied), mm.get("metadata_fill", 0)),
        ("Archive backups made", knowledge["archive_copies"], mm.get("archive_backup", 0)),
        ("Owners resolved for orphaned pages", knowledge["orphaned_pages_assigned_to_steward"], mm.get("owner_lookup", 0)),
        ("Knowledge gaps identified", knowledge["missing_sections_flagged"], mm.get("gap_identification", 0)),
    ]
    review_rows = [
        ("Review: approved without edits", quality["approved_no_edits"], mr.get("approve_no_edits", 0)),
        ("Review: approved with edits", quality["approved_with_edits"], mr.get("approve_with_edits", 0)),
        ("Review: rejected", quality["rejected"], mr.get("reject", 0)),
        ("Review: low-confidence triage", classification["needs_human"], mr.get("needs_human_triage", 0)),
    ]
    gross = sum(n * m for _, n, m in value_rows) / 60
    review_h = sum(n * m for _, n, m in review_rows) / 60
    value = {
        "currency": baselines.get("currency", ""),
        "loaded_hourly_rate": rate,
        "gross_hours_saved": round(gross, 1),
        "review_hours_spent": round(review_h, 1),
        "net_hours_saved": round(gross - review_h, 1),
        "net_cost_avoided": round((gross - review_h) * rate, 0),
        "hours_saved_per_gpu_hour": round((gross - review_h) / llm["gpu_busy_hours"], 1) if llm["gpu_busy_hours"] else None,
        "rows": [{"activity": a, "count": n, "minutes_each": m, "hours": round(n * m / 60, 2), "kind": "saved"} for a, n, m in value_rows]
        + [{"activity": a, "count": n, "minutes_each": m, "hours": round(-n * m / 60, 2), "kind": "review_cost"} for a, n, m in review_rows],
    }

    # ---------------------------------------------------------------- per space / per day
    per_space: dict[str, Counter] = defaultdict(Counter)
    for p in pages:
        sp = p["space_key"] or "?"
        per_space[sp]["pages_seen"] += 1
        per_space[sp][f"status_{p['status']}"] += 1
        per_space[sp]["excluded"] += p["excluded"] or 0
        if p["status"] == "applied":
            per_space[sp][f"standardized_{p['action']}"] += 1
    daily: dict[str, Counter] = defaultdict(Counter)
    for e in ev:
        daily[e["ts"][:10]][f"{e['tool']}.{e['event']}.{e['status']}"] += 1
    for c in calls:
        daily[c["ts"][:10]]["llm.calls"] += 1

    return {"generated_at": datetime.now().isoformat(timespec="seconds"), "usage": usage, "tools": tool_rows, "llm": llm,
            "classification": classification, "quality": quality, "knowledge": knowledge, "value": value,
            "per_space": {k: dict(v) for k, v in per_space.items()}, "daily": {k: dict(v) for k, v in sorted(daily.items())}}


def _fmt(v, pct: bool = False) -> str:
    if v is None:
        return "-"
    if pct and isinstance(v, (int, float)):
        return f"{v:.0%}"
    return f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


def _p(v) -> str:
    return _fmt(v, pct=True)


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def write_reports(ledger: Ledger, paths: DataPaths) -> dict:
    m = compute(ledger, load_baselines(paths))
    d = paths.metrics_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / "metrics.json").write_text(json.dumps(m, indent=2, default=str), encoding="utf-8")
    _write_csv(d / "value_metrics.csv", m["value"]["rows"])
    _write_csv(d / "tool_metrics.csv", m["tools"])
    _write_csv(d / "per_space.csv", [{"space": k, **v} for k, v in m["per_space"].items()])
    _write_csv(d / "daily_activity.csv", [{"date": k, **v} for k, v in m["daily"].items()])
    for table in ("events", "llm_calls", "reviews", "pages", "runs"):
        _write_csv(d / f"raw_{table}.csv", ledger.query(f"SELECT * FROM {table}"))

    v, q, k, l, u, c = m["value"], m["quality"], m["knowledge"], m["llm"], m["usage"], m["classification"]
    cur = v["currency"]
    md = [
        "# AI Lab Confluence Cleanser - value and usage metrics", "",
        f"Generated {m['generated_at']} from the local ledger. Value figures use the baselines in `metrics/baselines.yaml` "
        "(assumptions until replaced with measured times).", "",
        "## Headline", "",
        f"- **Net hours saved:** {_fmt(v['net_hours_saved'])} (gross {_fmt(v['gross_hours_saved'])} h, minus {_fmt(v['review_hours_spent'])} h of human review)",
        f"- **Net cost avoided:** {cur} {_fmt(v['net_cost_avoided'])} at {cur} {_fmt(v['loaded_hourly_rate'])}/h",
        f"- **Hours saved per GPU-hour:** {_fmt(v['hours_saved_per_gpu_hour'])}",
        f"- **Pages standardized:** {k['howto_standardized']} How-To, {k['troubleshoot_standardized']} Troubleshooting",
        f"- **Pages kept out of AI ingestion (tacit content):** {k['pages_excluded_from_ai']}",
        f"- **First-pass approval rate:** {_p(q['first_pass_approval_rate'])} (overall approval {_p(q['approval_rate'])})", "",
        "## Value breakdown", "", "| Activity | Count | Minutes each | Hours |", "|---|---|---|---|",
        *[f"| {r['activity']} | {r['count']} | {r['minutes_each']} | {r['hours']} |" for r in v["rows"]], "",
        "## Tool usage", "", "| Tool | Invocations | Success | Fail | Skipped | Errors | Success rate | Avg ms | p95 ms |", "|---|---|---|---|---|---|---|---|---|",
        *[f"| {t['tool']} | {t['invocations']} | {t['success']} | {t['fail']} | {t['skipped']} | {t['errors']} | {_p(t['success_rate'])} | {_fmt(t['avg_duration_ms'])} | {_fmt(t['p95_duration_ms'])} |" for t in m["tools"]], "",
        "## Local model (Gemma 4 via LiteLLM)", "",
        f"- Calls: {l['calls']} (success {_p(l['success_rate'])}, valid on first try {_p(l['first_try_valid_rate'])}, retries {_p(l['retry_share'])})",
        f"- Invalid outputs: {l['invalid_output']}; transport errors: {l['errors']}",
        f"- Latency: avg {_fmt(l['avg_latency_ms'])} ms, p50 {_fmt(l['p50_latency_ms'])} ms, p95 {_fmt(l['p95_latency_ms'])} ms; GPU-busy hours {l['gpu_busy_hours']}",
        f"- Tokens: {_fmt(l['prompt_tokens'])} in, {_fmt(l['completion_tokens'])} out", f"- Calls by tool: {l['calls_by_tool']}", "",
        "## Classification", "",
        f"- Pages classified: {c['classified']}; by type: {c['by_type']}",
        f"- Classified by heuristics without the LLM: {_p(c['heuristic_share'])}; average confidence {_fmt(c['avg_confidence'])}",
        f"- Routed to a human (low confidence or too long): {c['needs_human']}", "",
        "## Quality and review", "",
        f"- Fidelity checks: {q['fidelity']} (proposable {_p(q['fidelity_pass_rate'])}); top failure types: {q['top_fidelity_failures']}",
        f"- Proposed {q['proposed']} | approved {q['approved']} ({q['approved_no_edits']} without edits) | rejected {q['rejected']} | pending {q['pending_review']}",
        f"- Rejection reasons: {q['rejection_reasons']}; median review turnaround: {_fmt(q['median_review_turnaround_hours'])} h", "",
        "## Knowledge outcomes", "",
        *[f"- {key.replace('_', ' ').capitalize()}: {_fmt(val)}" for key, val in k.items()], "",
        "## Usage", "", *[f"- {key.replace('_', ' ').capitalize()}: {_fmt(val)}" for key, val in u.items()], "",
        "CSV files in this folder (`value_metrics.csv`, `tool_metrics.csv`, `per_space.csv`, `daily_activity.csv`, `raw_*.csv`) "
        "can be loaded into Power BI or a future dashboard.",
    ]
    (d / "metrics_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return m
