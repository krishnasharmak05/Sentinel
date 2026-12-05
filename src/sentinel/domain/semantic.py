"""Validated semantic-analysis request and response models."""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .findings import Severity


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


class SemanticCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,63}$")
    policy_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    category: str = Field(min_length=1, max_length=64)
    severity: Severity
    title: str = Field(min_length=1, max_length=256)
    explanation: str = Field(min_length=1, max_length=4_000)
    event_id: UUID
    quote: str = Field(min_length=1, max_length=20_000)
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
