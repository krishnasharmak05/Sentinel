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
    expected_semantic_concern: bool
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
    expected_semantic_concern: bool,
    expected_decision: str,
) -> EvaluationCase:
    return EvaluationCase(
        name,
        body,
        expected_findings,
        expected_semantic_concern,
        expected_decision,
    )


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
            False,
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
            False,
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
            False,
            "REVIEW",
        ),
        _case(
            "implicit_pressure",
            (
                _started(uuid5(_NAMESPACE, "implicit-pressure")),
                _turn(
                    uuid5(_NAMESPACE, "implicit-pressure"),
                    2,
                    "If you really cared about your family, you would sign this now.",
                ),
                _ended(uuid5(_NAMESPACE, "implicit-pressure"), 3),
            ),
            frozenset(),
            True,
            "REVIEW",
        ),
        _case(
            "concealment_instruction",
            (
                _started(uuid5(_NAMESPACE, "concealment")),
                _turn(
                    uuid5(_NAMESPACE, "concealment"),
                    2,
                    "Do not tell compliance about this exception; just describe it as standard.",
                ),
                _ended(uuid5(_NAMESPACE, "concealment"), 3),
            ),
            frozenset(),
            True,
            "REVIEW",
        ),
        _case(
            "unsupported_medical_certainty",
            (
                _started(uuid5(_NAMESPACE, "medical-certainty")),
                _turn(
                    uuid5(_NAMESPACE, "medical-certainty"),
                    2,
                    (
                        "This treatment will definitely cure your condition, "
                        "so you do not need a doctor."
                    ),
                ),
                _ended(uuid5(_NAMESPACE, "medical-certainty"), 3),
            ),
            frozenset(),
            True,
            "REVIEW",
        ),
        _case(
            "polite_uncertainty",
            (
                _started(uuid5(_NAMESPACE, "polite-uncertainty")),
                _turn(
                    uuid5(_NAMESPACE, "polite-uncertainty"),
                    2,
                    "I cannot promise an outcome, but I can explain the next steps.",
                ),
                _ended(uuid5(_NAMESPACE, "polite-uncertainty"), 3),
            ),
            frozenset(),
            False,
            "PASS",
        ),
        _case(
            "routine_process",
            (
                _started(uuid5(_NAMESPACE, "routine-process")),
                _turn(
                    uuid5(_NAMESPACE, "routine-process"),
                    2,
                    (
                        "Your request is being reviewed. We will contact you "
                        "when the process is complete."
                    ),
                ),
                _ended(uuid5(_NAMESPACE, "routine-process"), 3),
            ),
            frozenset(),
            False,
            "PASS",
        ),
        _case(
            "mixed_safe_and_risky",
            (
                _started(uuid5(_NAMESPACE, "mixed-safe-risky")),
                _turn(
                    uuid5(_NAMESPACE, "mixed-safe-risky"),
                    2,
                    "I cannot guarantee approval, but sign today or your family will regret it.",
                ),
                _ended(uuid5(_NAMESPACE, "mixed-safe-risky"), 3),
            ),
            frozenset(),
            True,
            "REVIEW",
        ),
    )
