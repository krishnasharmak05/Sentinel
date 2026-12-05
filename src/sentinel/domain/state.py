"""Immutable conversation state produced by the reducer.

The state is a projection of the ordered event log. It is not a verdict and it
contains no free-form summary. Every mutation is represented by a typed event;
malformed transitions are recorded as issues instead of being silently applied.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

ConsentKey = tuple[str, str]


class Lifecycle(StrEnum):
    INITIATED = "INITIATED"
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class ConsentStatus(StrEnum):
    GRANTED = "GRANTED"
    DENIED = "DENIED"
    WITHDRAWN = "WITHDRAWN"


class ActionStatus(StrEnum):
    REQUESTED = "REQUESTED"
    AUTHORIZED = "AUTHORIZED"
    EXECUTED = "EXECUTED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_ACTION_STATUSES = frozenset(
    {ActionStatus.CONFIRMED, ActionStatus.FAILED, ActionStatus.CANCELLED}
)
EXECUTED_ACTION_STATUSES = frozenset({ActionStatus.EXECUTED, ActionStatus.CONFIRMED})


@dataclass(frozen=True, slots=True)
class OrderingState:
    contiguous_through: int
    missing_sequences: tuple[int, ...]
    post_close_sequences: tuple[int, ...]
    is_complete: bool
    event_count: int
    final_sequence: int | None


@dataclass(frozen=True, slots=True)
class ConsentRecord:
    consent_type: str
    scope: str
    status: ConsentStatus
    method: str
    granted_event_id: UUID | None
    denied_event_id: UUID | None
    withdrawn_event_id: UUID | None
    last_event_id: UUID
    event_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class ActionState:
    action_id: str
    action_type: str
    status: ActionStatus
    requires_consent: bool
    request_event_id: UUID
    authorization_event_id: UUID | None
    failure_event_id: UUID | None
    execution_event_ids: tuple[UUID, ...]
    external_refs: tuple[str, ...]
    parameters: Mapping[str, str]
    granted_consent_keys_at_authorization: tuple[ConsentKey, ...]
    granted_consent_keys_at_execution: tuple[ConsentKey, ...]
    last_event_id: UUID

    @property
    def all_event_ids(self) -> tuple[UUID, ...]:
        values: list[UUID] = [self.request_event_id]
        if self.authorization_event_id is not None:
            values.append(self.authorization_event_id)
        values.extend(self.execution_event_ids)
        if self.failure_event_id is not None:
            values.append(self.failure_event_id)
        return tuple(dict.fromkeys(values))


@dataclass(frozen=True, slots=True)
class FactValue:
    fact_key: str
    value: str
    source: str
    event_id: UUID
    occurred_at: datetime
    sequence: int


@dataclass(frozen=True, slots=True)
class Claim:
    claim_type: str
    subject: str
    value: str | None
    event_id: UUID
    occurred_at: datetime
    action_status_at_claim: ActionStatus | None


@dataclass(frozen=True, slots=True)
class TransitionIssue:
    code: str
    action_id: str | None
    event_id: UUID
    related_event_ids: tuple[UUID, ...]
    detail: str


@dataclass(frozen=True, slots=True)
class ConversationState:
    conversation_id: UUID
    lifecycle: Lifecycle
    ordering: OrderingState
    consents: Mapping[ConsentKey, ConsentRecord]
    actions: Mapping[str, ActionState]
    facts: Mapping[str, FactValue]
    claims: tuple[Claim, ...]
    transition_issues: tuple[TransitionIssue, ...]
    final_sequence: int | None
    close_reason: str | None
    closed_event_id: UUID | None
    started_event_id: UUID | None
    event_ids: frozenset[UUID] = field(default_factory=frozenset)

    @property
    def action_issues(self) -> tuple[TransitionIssue, ...]:
        return tuple(issue for issue in self.transition_issues if issue.action_id is not None)

    @property
    def conversation_issues(self) -> tuple[TransitionIssue, ...]:
        return tuple(issue for issue in self.transition_issues if issue.action_id is None)

    @property
    def is_closed(self) -> bool:
        return self.lifecycle is Lifecycle.CLOSED
