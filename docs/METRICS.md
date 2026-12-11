# Metrics

All metrics come from the local SQLite ledger (`state/cleanser.db`). They don't depend on LiteLLM
Enterprise/Prometheus or on any external service. Run `cleanser metrics` to write:

- `metrics/metrics_summary.md`: management summary
- `metrics/metrics.json`: every figure, machine-readable
- `metrics/value_metrics.csv`, `tool_metrics.csv`, `per_space.csv`, `daily_activity.csv`: ready for Power BI
- `metrics/raw_events.csv`, `raw_llm_calls.csv`, `raw_reviews.csv`, `raw_pages.csv`, `raw_runs.csv`: full detail

## What is recorded
- **events:** every tool action (classified, tagged, transformed, described, proposed, archived, approved,
  rejected, applied, exported) with status (success, fail, skip, error), duration, space, run and details.
- **llm_calls:** every model attempt, with tool, purpose, model, latency, prompt and completion tokens, schema validity,
  retry number and error. Each request also carries LiteLLM `metadata` (tool, run, page), so it can be matched
  against LiteLLM's own logs if you turn them on.
- **reviews:** proposed and decided times, decision, reviewer, whether the reviewer edited, and reject reason.
- **pages:** current state and content hashes (the basis for skipping pages that are already done).

## Metrics produced

| Group | Metrics |
|---|---|
| Usage | runs, operators, pages selected, distinct pages processed, first and last activity |
| Per tool | invocations, successes, failures, skips, errors, success rate, average and p95 duration |
| Model | calls, success rate, valid-on-first-try rate, retry share, invalid outputs, transport errors, average/p50/p95 latency, tokens in and out, **GPU-busy hours**, calls by tool and model |
| Classification | pages by content type, share handled by heuristics (no GPU), average confidence, routed to a person |
| Quality | fidelity pass/warn/fail, top failure types, proposed/approved/rejected/pending, **first-pass approval rate** (approved with no edits), approval rate, rejection reasons, median review turnaround |
| Knowledge outcomes | pages excluded from AI, How-To and Troubleshooting pages standardized, image descriptions live, sensitive images flagged, **knowledge gaps identified**, orphaned pages assigned to the steward, archive copies, pages exported |
| Value | gross hours saved, review hours spent, **net hours saved**, **net cost avoided**, **hours saved per GPU-hour**, with a breakdown by activity |
| Per space and per day | status counts and activity over time |

## How value is calculated

`net hours saved = Σ (count of activity × manual minutes) − Σ (reviews × review minutes)`, then ÷ 60.
Cost avoided = net hours × loaded hourly rate.

The minutes and the rate are in `metrics/baselines.yaml`. **They are placeholders until you measure
them.** Ask one or two SMEs to time themselves doing each activity by hand on 5–10 pages, and use the
medians. Quote the baselines alongside any value figure you report to management.

Only *approved* work counts as saved, so rejected or pending proposals add nothing. Review time is
always subtracted.
