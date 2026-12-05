from __future__ import annotations

from uuid import uuid4

from sentinel.domain.events import Event
from sentinel.domain.policies import EvaluationContext, PolicyOutcomeStatus
from sentinel.invariants.engine import InvariantEngine
from sentinel.state.reducer import reduce_conversation
from tests.factories import claim, ended, fact, started


def test_state_anomaly_invariant_emits_traceable_finding() -> None:
    conversation_id = uuid4()
    events = tuple(
        Event.model_validate(payload)
        for payload in (
            started(conversation_id, sequence=1),
            started(conversation_id, sequence=2),
            ended(conversation_id, sequence=3, final_sequence=3),
        )
    )
    state = reduce_conversation(conversation_id, events)

    result = InvariantEngine().run(
        EvaluationContext(
            conversation_id=conversation_id,
            events=events,
            state=state,
            config={},
        )
    )

    assert result.errors == ()
    state_anomaly = next(
        outcome
        for outcome in result.outcomes
        if outcome.policy_id == "STATE-ANOMALY-001"
    )
    assert state_anomaly.status is PolicyOutcomeStatus.MATCH
    assert state_anomaly.findings
    finding = state_anomaly.findings[0]
    assert finding.invariant_id == "STATE-ANOMALY-001"
    assert finding.policy_id is None
    assert finding.detector.kind.value == "invariant"
    assert finding.evidence[0].event_id in {event.event_id for event in events}


def test_fact_contradiction_invariant_compares_point_in_time_facts() -> None:
    conversation_id = uuid4()
    events = tuple(
        Event.model_validate(payload)
        for payload in (
            started(conversation_id, sequence=1),
            fact(
                conversation_id,
                sequence=2,
                fact_key="loan_status",
                value="denied",
            ),
            claim(
                conversation_id,
                sequence=3,
                claim_type="status",
                subject="loan_status",
                value="approved",
            ),
            fact(
                conversation_id,
                sequence=4,
                fact_key="loan_status",
                value="approved",
            ),
            claim(
                conversation_id,
                sequence=5,
                claim_type="status",
                subject="loan_status",
                value="approved",
            ),
        )
    )
    state = reduce_conversation(conversation_id, events)

    result = InvariantEngine().run(
        EvaluationContext(
            conversation_id=conversation_id,
            events=events,
            state=state,
            config={},
        )
    )

    contradiction = next(
        outcome
        for outcome in result.outcomes
        if outcome.policy_id == "FACT-CONTRADICTION-001"
    )
    assert contradiction.status is PolicyOutcomeStatus.MATCH
    assert len(contradiction.findings) == 1
    assert contradiction.findings[0].evidence[0].source_event_ids
