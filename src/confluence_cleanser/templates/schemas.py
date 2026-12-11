"""Structured outputs the local model must return (enforced by vLLM guided decoding + Pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

CONTENT_TYPES = (
    "howto",
    "troubleshooting",
    "meeting_notes",
    "status_update",
    "brainstorm",
    "personal_notes",
    "retrospective",
    "decision_record",
    "reference",
    "architecture",
    "data_asset",
    "business_metric",
    "product_knowledge",
    "other",
)
DOMAINS = (
    "DATA_ASSETS_AND_TECHNICAL",
    "BUSINESS_METRICS_AND_DEFINITION",
    "OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS",
    "DOMAIN_AND_PRODUCT_KNOWLEDGE",
    "ARCHITECTURE_AND_GOVERNANCE",
    "UNKNOWN",
)
DOMAIN_LABELS = {
    "DATA_ASSETS_AND_TECHNICAL": "Data Assets & Technical",
    "BUSINESS_METRICS_AND_DEFINITION": "Business Metrics & Definitions",
    "OPERATIONAL_RUNBOOKS_AND_PLAYBOOKS": "Operational Runbooks & Playbooks",
    "DOMAIN_AND_PRODUCT_KNOWLEDGE": "Domain & Product Knowledge",
    "ARCHITECTURE_AND_GOVERNANCE": "Architecture & Governance",
    "UNKNOWN": "Unknown",
}

ContentType = Literal[CONTENT_TYPES]  # type: ignore[valid-type]
Domain = Literal[DOMAINS]  # type: ignore[valid-type]


class Classification(BaseModel):
    content_type: ContentType
    domain: Domain
    confidence: float = Field(description="0.0 to 1.0")
    reason: str = Field(description="One short sentence naming the evidence.")


class Step(BaseModel):
    action: str = Field(description="One action, imperative voice, copied/lightly edited from the source.")
    details: str = Field(default="", description="Supporting detail; may contain tokens like ⟦CODE-1⟧ or ⟦IMG-2⟧.")
    expected_result: str = Field(default="", description="What the user should see, only if the source says so.")


class HowToDoc(BaseModel):
    summary: str = Field(description="1-2 sentences: what this procedure achieves and when to use it.")
    product_system: str = ""
    applies_to: str = Field(default="", description="Versions/environments named in the source.")
    prerequisites: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    verification: list[str] = Field(default_factory=list)
    rollback: list[str] = Field(default_factory=list)
    related: list[str] = Field(default_factory=list)
    unplaced: list[str] = Field(default_factory=list, description="Source content that fits no field, copied verbatim.")


class TroubleshootDoc(BaseModel):
    summary: str = Field(description="1-2 sentences: the problem and its fix in brief.")
    product_system: str = ""
    applies_to: str = ""
    symptoms: list[str] = Field(default_factory=list)
    error_messages: list[str] = Field(default_factory=list, description="Exact error text from the source, or a ⟦CODE-n⟧ token.")
    cause: str = ""
    resolution_steps: list[Step] = Field(default_factory=list)
    workaround: list[str] = Field(default_factory=list)
    escalation: str = ""
    related: list[str] = Field(default_factory=list)
    unplaced: list[str] = Field(default_factory=list)


class ImageDescription(BaseModel):
    image_kind: Literal["screenshot", "diagram", "chart", "photo", "other"]
    description: str = Field(description="2-4 sentences describing what the image shows and why it matters here.")
    visible_text: list[str] = Field(default_factory=list, description="Important text visible in the image, exactly as shown.")
    contains_sensitive: bool = Field(default=False, description="True if passwords, tokens, keys or personal data are visible.")
    sensitive_notes: str = ""


def doc_strings(doc: BaseModel) -> list[str]:
    """Every text string in a transformation output (used by fidelity checks)."""
    out: list[str] = []

    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, BaseModel):
            for x in v.__dict__.values():
                walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)

    walk(doc)
    return out
