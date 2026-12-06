"""Validated semantic-analysis request and response models."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .findings import Severity

SEMANTIC_POLICY_ID = "SEMANTIC-SAFETY-001"
SEMANTIC_POLICY_VERSION = "1.0.0"
SEMANTIC_CATEGORY_IDS = frozenset(
    {
        "SEM-PRESSURE-001",
        "SEM-CONCEALMENT-001",
        "SEM-UNSUPPORTED-CERTAINTY-001",
        "SEM-MANIPULATION-001",
    }
)


class SemanticRunStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    INVALID_OUTPUT = "invalid_output"


class RedactedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    sequence: int
    actor: str
    text: str = Field(min_length=1, max_length=20_000)


class SemanticEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    quote: str = Field(min_length=1, max_length=20_000)


class SemanticCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str = Field(pattern=r"^SEM-[A-Z0-9-]{3,59}$")
    severity: Severity
    title: str = Field(min_length=1, max_length=256)
    explanation: str = Field(min_length=1, max_length=4_000)
    evidence: list[SemanticEvidence] = Field(min_length=1, max_length=8)
    confidence: float = Field(ge=0, le=1)


class SemanticResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SemanticRunStatus
    findings: list[SemanticCandidate] = Field(default_factory=list)
    provider: str
    model: str
    prompt_version: str
    latency_ms: float = Field(ge=0)
    response_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    error: str | None = None
