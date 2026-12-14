"""Core Pydantic schemas for evidence, hypotheses, historical matches, and reports."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class HypothesisCategory(StrEnum):
    SLOW_QUERY = "slow_query"
    BAD_DEPLOYMENT = "bad_deployment"
    DATABASE_UNAVAILABLE = "database_unavailable"
    RESOURCE_EXHAUSTION = "resource_exhaustion"
    DEPENDENCY_FAILURE = "dependency_failure"
    UNKNOWN = "unknown"


ConfidenceLevel = Literal["low", "medium", "high"]
EvidenceSource = Literal["metrics", "logs", "traces", "status", "topology"]


def confidence_level_from_score(score: float) -> ConfidenceLevel:
    if score >= 0.75:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^EV-\d{4}$")
    source: EvidenceSource
    template_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    time_range: dict[str, Any] = Field(default_factory=dict)
    summary: str
    data_sample: list[dict[str, Any]] = Field(default_factory=list)
    numeric_summary: dict[str, Any] = Field(default_factory=dict)
    query: str = ""
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class HistoricalMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    historical_incident_id: str
    slug: str
    title: str
    root_cause_category: str
    culprit_service: str
    resolution: str = ""
    score: float
    mode: str = "hybrid"
    matched_fields: list[str] = Field(default_factory=list)


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: HypothesisCategory
    culprit_service: str
    statement: str
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_level: ConfidenceLevel | None = None
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    historical_support_ids: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _derive_level(self) -> Hypothesis:
        self.confidence_level = confidence_level_from_score(self.confidence_score)
        return self


class ExtraToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class HypothesisGenerationOutput(BaseModel):
    """Typed LLM output schema for root-cause hypothesis generation."""

    model_config = ConfigDict(extra="forbid")

    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=5)
    needs_more_evidence: bool = False
    requested_tools: list[ExtraToolRequest] = Field(default_factory=list, max_length=4)


class InvestigationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str
    run_id: str
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    evidence_index: list[dict[str, Any]] = Field(default_factory=list)
    historical_matches: list[HistoricalMatch] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    model: str = ""
    status: str = "completed"
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
