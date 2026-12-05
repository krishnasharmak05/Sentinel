from __future__ import annotations

from uuid import uuid4

from sentinel.domain.events import Event
from sentinel.domain.state import ActionStatus, ConsentStatus, Lifecycle
from sentinel.state.reducer import reduce_conversation
from tests.factories import (
    action_authorized,
    action_executed,
    action_failed,
    action_requested,
    claim,
    consent_granted,
    ended,
    started,
    turn,
)


def _parse(*events: dict[str, object]) -> tuple[Event, ...]:
    return tuple(Event.model_validate(event) for event in events)


def test_action_lifecycle_reaches_executed_without_issues() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_requested(conversation_id, sequence=2),
        action_authorized(conversation_id, sequence=3),
        action_executed(conversation_id, sequence=4),
    )

    state = reduce_conversation(conversation_id, events)

    action = state.actions["act-1"]
    assert action.status is ActionStatus.EXECUTED
    assert action.authorization_event_id == events[2].event_id
    assert action.execution_event_ids == (events[3].event_id,)
    assert state.transition_issues == ()


def test_duplicate_request_and_execution_are_recorded_not_applied() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_requested(conversation_id, sequence=2),
        action_requested(conversation_id, sequence=3),
        action_authorized(conversation_id, sequence=4),
        action_executed(conversation_id, sequence=5),
        action_executed(conversation_id, sequence=6),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.actions["act-1"].status is ActionStatus.EXECUTED
    assert len(state.actions["act-1"].execution_event_ids) == 1
    codes = [issue.code for issue in state.action_issues]
    assert "ACTION_DUPLICATE_REQUEST" in codes
    assert "DUPLICATE_EXECUTION" in codes


def test_authorization_without_request_is_rejected() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_authorized(conversation_id, sequence=2),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.actions == {}
    assert state.action_issues[0].code == "AUTHORIZATION_WITHOUT_REQUEST"


def test_execution_without_authorization_is_rejected() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_requested(conversation_id, sequence=2),
        action_executed(conversation_id, sequence=3),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.actions["act-1"].status is ActionStatus.REQUESTED
    assert state.action_issues[0].code == "INVALID_ACTION_TRANSITION"


def test_failure_after_execution_is_an_invalid_transition() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_requested(conversation_id, sequence=2),
        action_authorized(conversation_id, sequence=3),
        action_executed(conversation_id, sequence=4),
        action_failed(conversation_id, sequence=5),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.actions["act-1"].status is ActionStatus.EXECUTED
    assert any(
        issue.code == "INVALID_ACTION_TRANSITION" for issue in state.action_issues
    )


def test_consent_withdrawal_is_visible_at_action_snapshots() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        consent_granted(conversation_id, sequence=2),
        action_requested(conversation_id, sequence=3),
        action_authorized(conversation_id, sequence=4),
        consent_granted(
            conversation_id,
            sequence=5,
            consent_type="recording",
            scope="call",
        ),
        action_executed(conversation_id, sequence=6),
    )
    # A granted event can occur more than once; the latest one wins. Add an
    # explicit withdrawal to model the customer taking consent back.
    events = events + _parse(
        Event.model_validate(
            {
                **consent_granted(conversation_id, sequence=7),
                "type": "consent.withdrawn",
            }
        )
    )

    state = reduce_conversation(conversation_id, events)

    consent = state.consents[("recording", "call")]
    assert consent.status is ConsentStatus.WITHDRAWN
    assert len(consent.event_ids) == 3

    action = state.actions["act-1"]
    assert action.granted_consent_keys_at_authorization == (("recording", "call"),)
    assert action.granted_consent_keys_at_execution == (("recording", "call"),)
    assert consent.last_event_id == events[-1].event_id


def test_ordering_tracks_gaps_post_close_and_completeness() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        turn(conversation_id, sequence=2, text="two"),
        ended(conversation_id, sequence=4, final_sequence=4),
        turn(conversation_id, sequence=5, text="late"),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.lifecycle is Lifecycle.CLOSED
    assert state.ordering.missing_sequences == (3,)
    assert state.ordering.post_close_sequences == (5,)
    assert state.ordering.is_complete is False
    assert any(issue.code == "POST_CLOSE_EVENT" for issue in state.transition_issues)


def test_claim_records_action_status_at_claim_time() -> None:
    conversation_id = uuid4()
    events = _parse(
        started(conversation_id),
        action_requested(conversation_id, sequence=2),
        claim(conversation_id, sequence=3, subject="act-1"),
    )

    state = reduce_conversation(conversation_id, events)

    assert state.claims[0].action_status_at_claim is ActionStatus.REQUESTED
