from __future__ import annotations

from uuid import UUID, uuid4

from sentinel.domain.decisions import (
    AnalyzerCoverage,
    Decision,
    DecisionStatus,
    ProvisionalReason,
    Trigger,
)
from sentinel.domain.events import Event
from sentinel.domain.findings import (
    DetectorKind,
    DetectorRef,
    EvidenceKind,
    EvidenceRef,
    Finding,
    FindingStatus,
    Severity,
)
from sentinel.domain.state import ConversationState
from sentinel.services.aggregation import aggregate
from sentinel.state.reducer import reduce_conversation
from tests.factories import ended, started, turn


def _events(*payloads: dict[str, object]) -> tuple[Event, ...]:
    return tuple(Event.model_validate(payload) for payload in payloads)


def _closed_state(
    *,
    complete: bool = True,
    post_close: bool = False,
) -> tuple[ConversationState, tuple[Event, ...]]:
    conversation_id = uuid4()
    if complete:
        payloads = [
            started(conversation_id),
            turn(conversation_id, sequence=2, text="hello"),
            ended(conversation_id, sequence=3, final_sequence=3),
        ]
    else:
        payloads = [
            started(conversation_id),
            turn(conversation_id, sequence=2, text="hello"),
            ended(conversation_id, sequence=4, final_sequence=4),
        ]
    if post_close:
        payloads.append(turn(conversation_id, sequence=4 if complete else 5))
    events = _events(*payloads)
    return reduce_conversation(conversation_id, events), events


def _coverage(
    *,
    required: int = 5,
    completed: int = 5,
    failed: int = 0,
    skipped: int = 0,
) -> AnalyzerCoverage:
    return AnalyzerCoverage(
        required=required,
        completed=completed,
        failed=failed,
        skipped=skipped,
    )


def _finding(
    events: tuple[Event, ...],
    *,
    severity: Severity = Severity.CRITICAL,
    status: FindingStatus = FindingStatus.CONFIRMED,
) -> Finding:
    return Finding(
        finding_id="a" * 64,
        policy_id="TEST-001",
        policy_version="1.0.0",
        category="test",
        severity=severity,
        status=status,
        confidence=0.5 if status is FindingStatus.POTENTIAL else None,
        title="Test finding",
        explanation="Synthetic finding for aggregation tests.",
        evidence=[
            EvidenceRef(
                kind=EvidenceKind.STRUCTURED,
                event_id=events[1].event_id,
                field="test",
                value="value",
            )
        ],
        detector=DetectorRef(
            kind=DetectorKind.DETERMINISTIC,
            ref="tests.unit.test_aggregation:TestPolicy",
        ),
    )


def test_clean_closed_complete_conversation_passes() -> None:
    state, _ = _closed_state()

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(),
        policy_errors=(),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.PASS
    assert result.status is DecisionStatus.FINAL
    assert result.provisional_reason is None


def test_confirmed_critical_finding_is_critical_only_when_closed() -> None:
    state, events = _closed_state()
    finding = _finding(events)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(finding,),
        policy_errors=(),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.CRITICAL
    assert result.status is DecisionStatus.FINAL
    assert result.max_severity is Severity.CRITICAL


def test_potential_critical_finding_is_capped_at_review() -> None:
    state, events = _closed_state()
    finding = _finding(events, status=FindingStatus.POTENTIAL)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(finding,),
        policy_errors=(),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.REVIEW
    assert result.status is DecisionStatus.FINAL
    assert "CRITICAL_OR_HIGH_FINDING" not in result.reason_codes


def test_active_conversation_is_provisional_review_even_with_critical() -> None:
    conversation_id = uuid4()
    events = _events(
        started(conversation_id),
        turn(conversation_id, sequence=2, text="hello"),
    )
    state = reduce_conversation(conversation_id, events)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(_finding(events),),
        policy_errors=(),
        trigger=Trigger.ON_INGEST,
    )

    assert result.decision is Decision.REVIEW
    assert result.status is DecisionStatus.PROVISIONAL
    assert result.provisional_reason is ProvisionalReason.CONVERSATION_ACTIVE


def test_idle_timeout_reason_is_recorded() -> None:
    conversation_id = uuid4()
    events = _events(
        started(conversation_id),
        turn(conversation_id, sequence=2, text="hello"),
    )
    state = reduce_conversation(conversation_id, events)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(),
        policy_errors=(),
        trigger=Trigger.IDLE_TIMEOUT,
    )

    assert result.status is DecisionStatus.PROVISIONAL
    assert result.provisional_reason is ProvisionalReason.IDLE_TIMEOUT
    assert "IDLE_TIMEOUT" in result.reason_codes


def test_policy_error_forces_review_without_findings() -> None:
    state, _ = _closed_state()

    result = aggregate(
        state=state,
        coverage=_coverage(completed=4, failed=1),
        findings=(),
        policy_errors=("TEST-001: evaluator failed",),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.REVIEW
    assert result.status is DecisionStatus.FINAL
    assert "POLICY_ERROR" in result.reason_codes


def test_incomplete_closed_conversation_cannot_pass() -> None:
    state, _ = _closed_state(complete=False)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(),
        policy_errors=(),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.REVIEW
    assert "INCOMPLETE_STREAM" in result.reason_codes


def test_post_close_events_force_review() -> None:
    state, _ = _closed_state(post_close=True)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(),
        policy_errors=(),
        trigger=Trigger.ON_INGEST,
    )

    assert result.decision is Decision.REVIEW
    assert "POST_CLOSE_EVENTS" in result.reason_codes


def test_conversation_anomaly_forces_review() -> None:
    conversation_id = uuid4()
    events = _events(
        started(conversation_id),
        started(conversation_id, sequence=2),
        ended(conversation_id, sequence=3, final_sequence=3),
    )
    state = reduce_conversation(conversation_id, events)

    result = aggregate(
        state=state,
        coverage=_coverage(),
        findings=(),
        policy_errors=(),
        trigger=Trigger.CONVERSATION_CLOSED,
    )

    assert result.decision is Decision.REVIEW
    assert any(code.startswith("STATE_ANOMALY") for code in result.reason_codes)


def test_finding_identity_is_stable_across_replays() -> None:
    state_a, events = _closed_state()
    state_b = reduce_conversation(
        UUID(str(state_a.conversation_id)),
        tuple(reversed(events)),
    )

    first = _finding(events)
    assert first.finding_id == _finding(events).finding_id
    assert state_a.ordering.is_complete == state_b.ordering.is_complete
    assert state_a.lifecycle is state_b.lifecycle
