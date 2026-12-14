"""Pydantic schemas for historical incident records, retrieval probes, and matches."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

HistoricalCategory = Literal[
    "slow_query",
    "bad_deployment",
    "database_unavailable",
    "resource_exhaustion",
    "dependency_failure",
]


class ResolutionActionHint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str
    params: dict[str, Any] = Field(default_factory=dict)


class HistoricalIncidentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=3)
    title: str = Field(min_length=5)
    symptoms: list[str] = Field(min_length=2)
    root_cause_category: HistoricalCategory
    culprit_service: str
    root_cause: str
    resolution: str
    resolution_actions: list[ResolutionActionHint] = Field(default_factory=list)
    severity: Literal["info", "warning", "critical"] = "warning"
    occurred_at: datetime
    tags: list[str] = Field(default_factory=list)
    source: Literal["synthetic"] = "synthetic"
    near_miss_distractor: bool = False

    def embedding_text(self) -> str:
        symptoms_text = "; ".join(self.symptoms)
        return (
            f"Title: {self.title}\n"
            f"Service: {self.culprit_service}\n"
            f"Symptoms: {symptoms_text}\n"
            f"Root cause: {self.root_cause}\n"
            f"Resolution: {self.resolution}"
        )


class ProbeRelevance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    grade: Literal[1, 2]


class RetrievalProbe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    probe_id: str
    query_text: str = Field(min_length=5)
    relevant: list[ProbeRelevance] = Field(default_factory=list)


class RetrievalResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    historical_incident_id: str
    slug: str
    title: str
    root_cause_category: str
    culprit_service: str
    resolution: str
    score: float
    mode: Literal["semantic", "keyword", "hybrid"]
    matched_fields: list[str] = Field(default_factory=list)
