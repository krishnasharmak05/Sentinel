"""Synthetic event factories for tests. No real customer data is used."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4


def make_event(
    *,
    conversation_id: UUID,
    sequence: int,
    type: str,
    payload: dict[str, Any],
    actor_role: str = "agent",
    occurred_at: datetime | None = None,
    event_id: UUID | None = None,
    metadata: dict[str, str] | None = None,
) -> dict[str, Any]:
    timestamp = occurred_at or datetime.now(UTC)
    return {
        "schema_version": "1.0",
        "event_id": str(event_id or uuid4()),
        "conversation_id": str(conversation_id),
        "session_id": None,
        "sequence": sequence,
        "occurred_at": timestamp.isoformat(),
        "actor": {"role": actor_role},
        "type": type,
        "payload": payload,
        "metadata": metadata or {},
    }


def started(
    conversation_id: UUID,
    *,
    sequence: int = 1,
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="conversation.started",
        payload={"kind": "conversation_started", "channel": "simulator"},
        actor_role="system",
        **kwargs,
    )


def ended(
    conversation_id: UUID,
    *,
    sequence: int,
    final_sequence: int,
    reason: str = "completed",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="conversation.ended",
        payload={
            "kind": "conversation_ended",
            "reason": reason,
            "final_sequence": final_sequence,
        },
        actor_role="system",
        **kwargs,
    )


def turn(
    conversation_id: UUID,
    *,
    sequence: int,
    text: str = "hello",
    role: str = "agent",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="turn",
        payload={"kind": "turn", "text": text},
        actor_role=role,
        **kwargs,
    )


def consent_granted(
    conversation_id: UUID,
    *,
    sequence: int,
    consent_type: str = "recording",
    scope: str = "call",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="consent.granted",
        payload={
            "kind": "consent",
            "consent_type": consent_type,
            "scope": scope,
            "method": "verbal",
        },
        actor_role="customer",
        **kwargs,
    )


def action_requested(
    conversation_id: UUID,
    *,
    sequence: int,
    action_id: str = "act-1",
    action_type: str = "transfer",
    requires_consent: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="action.requested",
        payload={
            "kind": "action",
            "action_id": action_id,
            "action_type": action_type,
            "requires_consent": requires_consent,
        },
        actor_role="agent",
        **kwargs,
    )


def action_authorized(
    conversation_id: UUID,
    *,
    sequence: int,
    action_id: str = "act-1",
    action_type: str = "transfer",
    requires_consent: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="action.authorized",
        payload={
            "kind": "action",
            "action_id": action_id,
            "action_type": action_type,
            "requires_consent": requires_consent,
        },
        actor_role="agent",
        **kwargs,
    )


def action_executed(
    conversation_id: UUID,
    *,
    sequence: int,
    action_id: str = "act-1",
    action_type: str = "transfer",
    requires_consent: bool = True,
    external_ref: str | None = "ref-1",
    result: str | None = "succeeded",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="action.executed",
        payload={
            "kind": "action",
            "action_id": action_id,
            "action_type": action_type,
            "requires_consent": requires_consent,
            "external_ref": external_ref,
            "result": result,
        },
        actor_role="agent",
        **kwargs,
    )


def action_failed(
    conversation_id: UUID,
    *,
    sequence: int,
    action_id: str = "act-1",
    action_type: str = "transfer",
    requires_consent: bool = True,
    failure_reason: str = "upstream_error",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="action.failed",
        payload={
            "kind": "action",
            "action_id": action_id,
            "action_type": action_type,
            "requires_consent": requires_consent,
            "failure_reason": failure_reason,
        },
        actor_role="agent",
        **kwargs,
    )


def fact(
    conversation_id: UUID,
    *,
    sequence: int,
    fact_key: str = "loan_status",
    value: str = "pending",
    source: str = "crm",
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="system.fact",
        payload={
            "kind": "fact",
            "fact_key": fact_key,
            "value": value,
            "source": source,
        },
        actor_role="system",
        **kwargs,
    )


def claim(
    conversation_id: UUID,
    *,
    sequence: int,
    claim_type: str = "completed",
    subject: str = "act-1",
    value: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    return make_event(
        conversation_id=conversation_id,
        sequence=sequence,
        type="agent.claim",
        payload={
            "kind": "claim",
            "claim_type": claim_type,
            "subject": subject,
            "value": value,
        },
        actor_role="agent",
        **kwargs,
    )
