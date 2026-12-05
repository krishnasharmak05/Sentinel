"""Typed conversation events.

The event envelope is strict (`extra="forbid"`) and versioned. Producer-supplied
`sequence` is the canonical ordering key within a conversation. Server-assigned
fields (`received_at`, `content_hash`) live outside the client model.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ActorRole(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"


class EventType(StrEnum):
    CONVERSATION_STARTED = "conversation.started"
    CONVERSATION_ENDED = "conversation.ended"
    TURN = "turn"
    CONSENT_GRANTED = "consent.granted"
    CONSENT_DENIED = "consent.denied"
    CONSENT_WITHDRAWN = "consent.withdrawn"
    ACTION_REQUESTED = "action.requested"
    ACTION_AUTHORIZED = "action.authorized"
    ACTION_EXECUTED = "action.executed"
    ACTION_FAILED = "action.failed"
    SYSTEM_FACT = "system.fact"
    AGENT_CLAIM = "agent.claim"
    CHECKPOINT = "checkpoint"


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: ActorRole
    actor_id: str | None = Field(default=None, max_length=128)


class _StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TurnPayload(_StrictPayload):
    kind: Literal["turn"] = "turn"
    text: str = Field(min_length=1, max_length=20_000)
    language: str | None = Field(default=None, max_length=16)
    asr_confidence: float | None = Field(default=None, ge=0, le=1)


class ConversationStartedPayload(_StrictPayload):
    kind: Literal["conversation_started"] = "conversation_started"
    channel: Literal["voice", "chat", "simulator"]
    campaign_id: str | None = Field(default=None, max_length=128)
    agent_version: str | None = Field(default=None, max_length=128)


class ConversationEndedPayload(_StrictPayload):
    kind: Literal["conversation_ended"] = "conversation_ended"
    reason: Literal["completed", "transferred", "abandoned", "error"]
    final_sequence: int = Field(ge=1)


class ConsentPayload(_StrictPayload):
    kind: Literal["consent"] = "consent"
    consent_type: str = Field(min_length=1, max_length=128)
    scope: str = Field(min_length=1, max_length=256)
    method: Literal["verbal", "dtmf", "written", "system"]
    evidence_ref: str | None = Field(default=None, max_length=256)


class ActionPayload(_StrictPayload):
    kind: Literal["action"] = "action"
    action_id: str = Field(min_length=1, max_length=128)
    action_type: str = Field(min_length=1, max_length=128)
    requires_consent: bool = False
    parameters: dict[str, str] = Field(default_factory=dict)
    external_ref: str | None = Field(default=None, max_length=256)
    result: Literal["succeeded", "failed"] | None = None
    failure_reason: str | None = Field(default=None, max_length=512)

    @field_validator("parameters")
    @classmethod
    def _validate_parameters(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 64:
            raise ValueError("action parameters may not contain more than 64 keys")
        for key, item in value.items():
            if len(key) > 128 or len(item) > 512:
                raise ValueError("action parameter keys/values exceed the configured length")
        return value


class FactPayload(_StrictPayload):
    kind: Literal["fact"] = "fact"
    fact_key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=2_000)
    source: str = Field(min_length=1, max_length=128)


class ClaimPayload(_StrictPayload):
    kind: Literal["claim"] = "claim"
    claim_type: Literal["completed", "approved", "amount", "status", "other"]
    subject: str = Field(min_length=1, max_length=128)
    value: str | None = Field(default=None, max_length=2_000)


class CheckpointPayload(_StrictPayload):
    kind: Literal["checkpoint"] = "checkpoint"
    label: str = Field(default="checkpoint", max_length=128)


Payload = Annotated[
    TurnPayload
    | ConversationStartedPayload
    | ConversationEndedPayload
    | ConsentPayload
    | ActionPayload
    | FactPayload
    | ClaimPayload
    | CheckpointPayload,
    Field(discriminator="kind"),
]


_PAYLOAD_TYPE_BY_EVENT_TYPE: dict[EventType, type[_StrictPayload]] = {
    EventType.CONVERSATION_STARTED: ConversationStartedPayload,
    EventType.CONVERSATION_ENDED: ConversationEndedPayload,
    EventType.TURN: TurnPayload,
    EventType.CONSENT_GRANTED: ConsentPayload,
    EventType.CONSENT_DENIED: ConsentPayload,
    EventType.CONSENT_WITHDRAWN: ConsentPayload,
    EventType.ACTION_REQUESTED: ActionPayload,
    EventType.ACTION_AUTHORIZED: ActionPayload,
    EventType.ACTION_EXECUTED: ActionPayload,
    EventType.ACTION_FAILED: ActionPayload,
    EventType.SYSTEM_FACT: FactPayload,
    EventType.AGENT_CLAIM: ClaimPayload,
    EventType.CHECKPOINT: CheckpointPayload,
}

_CONSENT_EVENT_TYPES = {
    EventType.CONSENT_GRANTED,
    EventType.CONSENT_DENIED,
    EventType.CONSENT_WITHDRAWN,
}


class Event(BaseModel):
    """A client-supplied conversation event."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    event_id: UUID
    conversation_id: UUID
    session_id: UUID | None = None
    sequence: int = Field(ge=1)
    occurred_at: datetime
    actor: Actor
    type: EventType
    payload: Payload
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("occurred_at")
    @classmethod
    def _normalize_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware (UTC is required)")
        return value.astimezone(UTC)

    @field_validator("metadata")
    @classmethod
    def _validate_metadata(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 32:
            raise ValueError("metadata may not contain more than 32 keys")
        for key, item in value.items():
            if len(key) > 256 or len(item) > 256:
                raise ValueError("metadata keys and values must be at most 256 characters")
        return value

    @model_validator(mode="after")
    def _validate_type_payload_and_actor(self) -> Self:
        expected_type = _PAYLOAD_TYPE_BY_EVENT_TYPE.get(self.type)
        if expected_type is None:
            raise ValueError(f"unsupported event type: {self.type.value}")
        if not isinstance(self.payload, expected_type):
            raise ValueError(
                f"payload kind {self.payload.kind!r} is not valid for "
                f"event type {self.type.value!r}"
            )

        if self.type is EventType.TURN and self.actor.role not in {
            ActorRole.AGENT,
            ActorRole.CUSTOMER,
        }:
            raise ValueError("turn events must be emitted by an agent or customer")
        if self.type in _CONSENT_EVENT_TYPES and self.actor.role not in {
            ActorRole.CUSTOMER,
            ActorRole.SYSTEM,
        }:
            raise ValueError("consent events must be emitted by a customer or system actor")

        if self.type is EventType.CONVERSATION_ENDED:
            ended = self.payload
            if (
                isinstance(ended, ConversationEndedPayload)
                and ended.final_sequence < self.sequence
            ):
                raise ValueError(
                    "final_sequence must be greater than or equal to the end event sequence"
                )

        return self


def canonical_event_json(event: Event) -> str:
    """Stable JSON used for duplicate comparison and content hashing."""

    return json.dumps(
        event.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def event_content_hash(event: Event) -> str:
    return hashlib.sha256(canonical_event_json(event).encode("utf-8")).hexdigest()


def event_from_record(record: dict[str, Any]) -> Event:
    """Parse a stored client event payload back into the typed model."""

    return Event.model_validate(record)
