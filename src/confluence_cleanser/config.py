"""Settings: loaded from <home>/config/settings.yaml, with environment-variable overrides.

Secrets (Confluence PAT, LiteLLM key) are never stored in the YAML file; the YAML names the
environment variable that holds them.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from . import __version__


class ConfluenceSettings(BaseModel):
    base_url: str = ""  # e.g. https://wiki.example.internal  (no trailing slash)
    token_env: str = "CONFLUENCE_PAT"  # env var holding the service account's personal access token
    verify_tls: bool | str = True  # True, False, or a path to an internal CA bundle
    timeout_s: int = 60
    page_size: int = 50
    jira_base_url: str = ""  # optional, used only when exporting Jira keys to Markdown links


class LLMSettings(BaseModel):
    base_url: str = "http://litellm.internal:4000/v1"  # LiteLLM OpenAI-compatible endpoint
    api_key_env: str = "LITELLM_API_KEY"
    model: str = "gemma-4-31b"  # model name as configured in LiteLLM
    vision_model: str | None = None  # defaults to `model`
    temperature: float = 0.0
    max_output_tokens: int = 4096
    max_input_tokens: int = 24000  # pages above this are routed to humans, not truncated
    timeout_s: int = 300
    use_json_schema: bool = True  # vLLM guided decoding via response_format=json_schema
    extra_body: dict[str, Any] = Field(default_factory=dict)  # e.g. {"chat_template_kwargs": {"enable_thinking": false}}
    http_retries: int = 3
    schema_retries: int = 1


class LabelSettings(BaseModel):
    exclude: str = "ai-ingest-exclude"
    generated: str = "ai-generated"
    archive: str = "ai-archive"
    review_pending: str = "ai-review-pending"
    reviewed: str = "ai-reviewed"
    image_described: str = "ai-image-described"
    howto: str = "kb-howto"
    troubleshoot: str = "kb-troubleshoot"
    # Reviewers signal decisions by adding these labels to the [PROPOSED] page.
    approve_signal: str = "ai-approve"
    reject_signal: str = "ai-reject"  # optional reason suffix, e.g. ai-reject-content-loss
    # Labels that Confluence blueprints apply automatically and that count as strong signals.
    meeting_signal_labels: list[str] = Field(default_factory=lambda: ["meeting-notes", "meeting_notes", "minutes"])
    howto_signal_labels: list[str] = Field(default_factory=lambda: ["kb-howto", "kb-how-to-article", "how-to", "howto"])
    troubleshoot_signal_labels: list[str] = Field(
        default_factory=lambda: ["kb-troubleshoot", "kb-troubleshooting-article", "troubleshooting"]
    )


class OwnerSettings(BaseModel):
    fallback_owner: str = "AI Lab - Data Steward"
    steward_usernames: list[str] = Field(default_factory=list)  # notified when the page owner is unknown or inactive
    active_users_file: str | None = None  # optional: one username per line (e.g. exported from LDAP)
    use_admin_active_users_api: bool = False  # requires admin rights for the service account
    review_cycle: str = "12 months"


class ArchiveSettings(BaseModel):
    root_title: str = "AI Archive"
    title_prefix: str = "[ARCHIVE {date}]"
    container_prefix: str = "[ARCHIVE]"
    restrict_edit: bool = True
    restrict_edit_users: list[str] = Field(default_factory=list)  # service account is always added
    restrict_edit_groups: list[str] = Field(default_factory=list)


class ReviewSettings(BaseModel):
    proposed_prefix: str = "[PROPOSED]"
    notes_title: str = "AI REVIEW NOTES - removed automatically on approval"


class ClassifierSettings(BaseModel):
    min_confidence: float = 0.70  # below this a page goes to `needs_human`
    heuristic_accept: float = 0.90  # heuristic scores at/above this skip the LLM
    tacit_types: list[str] = Field(
        default_factory=lambda: ["meeting_notes", "status_update", "brainstorm", "personal_notes", "retrospective"]
    )
    max_chars_for_classification: int = 12000


class FidelitySettings(BaseModel):
    coverage_fail: float = 0.70
    coverage_warn: float = 0.85
    novel_warn: float = 0.20
    novel_fail: float = 0.40


class ImageSettings(BaseModel):
    enabled: bool = True
    max_bytes: int = 8_000_000
    max_per_page: int = 25
    context_chars: int = 600
    panel_title: str = "AI-generated image description"


class Settings(BaseModel):
    home: Path = Path("./cleanser-data")
    pipeline_version: str = __version__
    operator: str = Field(default_factory=lambda: os.environ.get("CLEANSER_OPERATOR", os.environ.get("USER", "operator")))
    confluence: ConfluenceSettings = Field(default_factory=ConfluenceSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    labels: LabelSettings = Field(default_factory=LabelSettings)
    owners: OwnerSettings = Field(default_factory=OwnerSettings)
    archive: ArchiveSettings = Field(default_factory=ArchiveSettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    classifier: ClassifierSettings = Field(default_factory=ClassifierSettings)
    fidelity: FidelitySettings = Field(default_factory=FidelitySettings)
    images: ImageSettings = Field(default_factory=ImageSettings)

    def secret(self, env_name: str) -> str:
        value = os.environ.get(env_name, "")
        return value


ENV_OVERRIDES = {
    "CLEANSER_CONFLUENCE_URL": ("confluence", "base_url"),
    "CLEANSER_LLM_URL": ("llm", "base_url"),
    "CLEANSER_LLM_MODEL": ("llm", "model"),
}


def default_home() -> Path:
    return Path(os.environ.get("CLEANSER_HOME", "./cleanser-data")).resolve()


def load_settings(home: Path | None = None) -> Settings:
    home = (home or default_home()).resolve()
    data: dict[str, Any] = {}
    cfg = home / "config" / "settings.yaml"
    if cfg.exists():
        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
    for env, (section, key) in ENV_OVERRIDES.items():
        if os.environ.get(env):
            data.setdefault(section, {})[key] = os.environ[env]
    data["home"] = home
    return Settings.model_validate(data)


def settings_template() -> str:
    """The commented settings.yaml written by `cleanser init`."""
    return (Path(__file__).parent / "resources" / "settings.example.yaml").read_text(encoding="utf-8")
