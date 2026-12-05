"""Read models exposed by the query API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .events import Actor, EventType


class ConversationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    lifecycle: str
    event_count: int
    last_sequence: int | None
    final_sequence: int | None
    contiguous_through: int
    missing_sequences: list[int]
    closed: bool
    is_complete: bool
    post_close_count: int
    transcript_chars: int
    first_occurred_at: datetime | None
    last_occurred_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EventRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str
    event_id: UUID
    conversation_id: UUID
    session_id: UUID | None = None
    sequence: int
    occurred_at: datetime
    actor: Actor
    type: EventType
    payload: dict[str, Any]
    metadata: dict[str, str] = Field(default_factory=dict)
    received_at: datetime
    content_hash: str
