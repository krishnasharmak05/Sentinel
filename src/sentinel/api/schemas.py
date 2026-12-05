"""Request and response schemas for the ingestion API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class IngestReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    conversation_id: UUID
    sequence: int
    received_at: datetime
    duplicate: bool
    status: Literal["accepted", "duplicate"]


class BatchIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[Any]


class BatchItemResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int
    status: Literal["accepted", "duplicate", "rejected"]
    event_id: UUID | None = None
    conversation_id: UUID | None = None
    sequence: int | None = None
    receipt: IngestReceipt | None = None
    error: ErrorBody | None = None


class BatchIngestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    results: list[BatchItemResult]
    accepted: int
    duplicates: int
    rejected: int
