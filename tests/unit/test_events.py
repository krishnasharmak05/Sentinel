from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sentinel.domain.events import Event, canonical_event_json, event_content_hash
from tests.factories import make_event, turn


def test_event_accepts_utc_timestamp() -> None:
    event = Event.model_validate(turn(uuid4(), sequence=1, text="hello"))
    assert event.sequence == 1
    assert event.payload.text == "hello"  # type: ignore[union-attr]


def test_naive_timestamp_is_rejected() -> None:
    conversation_id = uuid4()
    payload = make_event(
        conversation_id=conversation_id,
        sequence=1,
        type="turn",
        payload={"kind": "turn", "text": "hello"},
        occurred_at=datetime(2026, 1, 1, 12, 0, 0),
    )
    with pytest.raises(ValidationError, match="timezone-aware"):
        Event.model_validate(payload)


def test_payload_kind_must_match_event_type() -> None:
    conversation_id = uuid4()
    payload = make_event(
        conversation_id=conversation_id,
        sequence=1,
        type="turn",
        payload={
            "kind": "consent",
            "consent_type": "recording",
            "scope": "call",
            "method": "verbal",
        },
        actor_role="customer",
    )
    with pytest.raises(ValidationError, match="payload kind"):
        Event.model_validate(payload)


def test_final_sequence_cannot_precede_end_event() -> None:
    conversation_id = uuid4()
    payload = make_event(
        conversation_id=conversation_id,
        sequence=5,
        type="conversation.ended",
        payload={
            "kind": "conversation_ended",
            "reason": "completed",
            "final_sequence": 4,
        },
        actor_role="system",
    )
    with pytest.raises(ValidationError, match="final_sequence"):
        Event.model_validate(payload)


def test_metadata_is_bounded() -> None:
    conversation_id = uuid4()
    payload = turn(
        conversation_id,
        sequence=1,
        metadata={f"k{index}": "v" for index in range(33)},
    )
    with pytest.raises(ValidationError, match="32 keys"):
        Event.model_validate(payload)


def test_canonical_hash_is_stable_across_metadata_order() -> None:
    conversation_id = uuid4()
    event_id = uuid4()
    occurred_at = datetime.now(UTC)
    first = Event.model_validate(
        turn(
            conversation_id,
            sequence=1,
            event_id=event_id,
            occurred_at=occurred_at,
            metadata={"b": "2", "a": "1"},
        )
    )
    second = Event.model_validate(
        turn(
            conversation_id,
            sequence=1,
            event_id=event_id,
            occurred_at=occurred_at,
            metadata={"a": "1", "b": "2"},
        )
    )

    assert canonical_event_json(first) == canonical_event_json(second)
    assert event_content_hash(first) == event_content_hash(second)


def test_turn_requires_agent_or_customer_actor() -> None:
    conversation_id = uuid4()
    payload = make_event(
        conversation_id=conversation_id,
        sequence=1,
        type="turn",
        payload={"kind": "turn", "text": "hello"},
        actor_role="system",
    )
    with pytest.raises(ValidationError, match="agent or customer"):
        Event.model_validate(payload)
