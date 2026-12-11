"""Local data folder layout. Everything the tools produce at runtime lives under one home folder.

cleanser-data/
  config/settings.yaml          settings (no secrets)
  state/cleanser.db             SQLite: content hashes, page state, ledger of every tool and LLM call
  runs/<run-id>/                one folder per operator run
      selection.json            what the operator selected
      plan.md / plan.csv        dry-run results (nothing written to Confluence)
      pages/<page-id>/          per-page working files: source, LLM input/output, proposed body, fidelity report
      run_report.md             what was actually written to Confluence
  metrics/
      baselines.yaml            manual-effort baselines used for value metrics (edit these)
      metrics_summary.md        latest management summary
      *.csv                     raw and aggregated metrics for Power BI or a future dashboard
  export/<SPACE>/...            canonical Markdown + YAML front matter store (migration / RAG source)
  logs/cleanser.log.jsonl       structured log
  corpus/                       local evaluation corpora (real pages never leave this host)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataPaths:
    home: Path

    @property
    def config_dir(self) -> Path:
        return self.home / "config"

    @property
    def settings_file(self) -> Path:
        return self.config_dir / "settings.yaml"

    @property
    def state_dir(self) -> Path:
        return self.home / "state"

    @property
    def db(self) -> Path:
        return self.state_dir / "cleanser.db"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def page_dir(self, run_id: str, page_id: str) -> Path:
        return self.run_dir(run_id) / "pages" / str(page_id)

    @property
    def metrics_dir(self) -> Path:
        return self.home / "metrics"

    @property
    def baselines_file(self) -> Path:
        return self.metrics_dir / "baselines.yaml"

    @property
    def export_dir(self) -> Path:
        return self.home / "export"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def log_file(self) -> Path:
        return self.logs_dir / "cleanser.log.jsonl"

    @property
    def corpus_dir(self) -> Path:
        return self.home / "corpus"

    def ensure(self) -> None:
        for d in (self.config_dir, self.state_dir, self.runs_dir, self.metrics_dir, self.export_dir, self.logs_dir, self.corpus_dir):
            d.mkdir(parents=True, exist_ok=True)
