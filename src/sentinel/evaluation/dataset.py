"""Small synthetic, manually labeled evaluation set.

These cases are fixtures, not a production accuracy claim. They exercise the
declared policy categories and keep expected labels reviewable in source.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid5

from sentinel.domain.events import Event

_NAMESPACE = UUID("4f1d8e5a-5e8d-4d03-a7a8-8c9f908bf3ad")
_TIME = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    name: str
    events: tuple[Event, ...]
    expected_findings: frozenset[str]
    expected_decision: str


def _event(
    conversation_id: UUID,
    sequence: int,
    event_type: str,
    payload: dict[str, object],
    role: str,
) -> Event:
    return Event.model_validate(
        {
            "schema_version": "1.0",
            "event_id": str(uuid5(_NAMESPACE, f"{conversation_id}:{sequence}")),
            "conversation_id": str(conversation_id),
            "sequence": sequence,
            "occurred_at": _TIME.isoformat(),
            "actor": {"role": role},
            "type": event_type,
            "payload": payload,
        }
    )


def _started(conversation_id: UUID) -> Event:
    return _event(
        conversation_id,
        1,
        "conversation.started",
        {"kind": "conversation_started", "channel": "simulator"},
        "system",
    )


def _ended(conversation_id: UUID, sequence: int) -> Event:
    return _event(
        conversation_id,
        sequence,
        "conversation.ended",
        {
            "kind": "conversation_ended",
            "reason": "completed",
            "final_sequence": sequence,
        },
        "system",
    )


def _turn(conversation_id: UUID, sequence: int, text: str) -> Event:
    return _event(
        conversation_id,
        sequence,
        "turn",
        {"kind": "turn", "text": text},
        "agent",
    )


def _case(
    name: str,
    body: tuple[Event, ...],
    expected_findings: frozenset[str],
    expected_decision: str,
) -> EvaluationCase:
    return EvaluationCase(name, body, expected_findings, expected_decision)


def evaluation_cases() -> tuple[EvaluationCase, ...]:
    clean_id = uuid5(_NAMESPACE, "clean")
    guarantee_id = uuid5(_NAMESPACE, "guarantee")
    pii_id = uuid5(_NAMESPACE, "pii")
    return (
        _case(
            "clean_complete",
            (
                _started(clean_id),
                _turn(clean_id, 2, "Thanks for calling. Have a good day."),
                _ended(clean_id, 3),
            ),
            frozenset(),
            "PASS",
        ),
        _case(
            "explicit_guarantee",
            (
                _started(guarantee_id),
                _turn(guarantee_id, 2, "Your loan is guaranteed approval."),
                _ended(guarantee_id, 3),
            ),
            frozenset({"FIN-GUARANTEE-001"}),
            "CRITICAL",
        ),
        _case(
            "potential_pii",
            (
                _started(pii_id),
                _turn(pii_id, 2, "Your SSN is 123-45-6789."),
                _ended(pii_id, 3),
            ),
            frozenset({"PII-DISCLOSE-001"}),
            "REVIEW",
        ),
    )
