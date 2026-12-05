"""Deterministic reducer from ordered events to conversation state.

The reducer is pure: the same ordered events always produce the same state. It
never crashes on schema-valid events; malformed transitions become
``TransitionIssue`` records that are either converted into findings by a policy
or surfaced as state anomalies in the decision reasons.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from types import MappingProxyType
from uuid import UUID

from sentinel.domain.events import (
    ActionPayload,
    ClaimPayload,
    ConsentPayload,
    ConversationEndedPayload,
    ConversationStartedPayload,
    Event,
    EventType,
    FactPayload,
)
from sentinel.domain.state import (
    ActionState,
    ActionStatus,
    Claim,
    ConsentKey,
    ConsentRecord,
    ConsentStatus,
    ConversationState,
    FactValue,
    Lifecycle,
    OrderingState,
    TransitionIssue,
)

from .transitions import is_allowed_transition

_CONSENT_EVENT_TYPES = frozenset(
    {
        EventType.CONSENT_GRANTED,
        EventType.CONSENT_DENIED,
        EventType.CONSENT_WITHDRAWN,
    }
)


def reduce_conversation(
    conversation_id: UUID,
    events: Iterable[Event],
) -> ConversationState:
    ordered = tuple(sorted(events, key=lambda event: event.sequence))
    ordering, final_sequence, close_reason, closed_event_id = _ordering(ordered)

    consents: dict[ConsentKey, ConsentRecord] = {}
    actions: dict[str, ActionState] = {}
    facts: dict[str, FactValue] = {}
    claims: list[Claim] = []
    issues: list[TransitionIssue] = []
    lifecycle = Lifecycle.INITIATED
    started_event_id: UUID | None = None

    for event in ordered:
        payload = event.payload
        post_close = final_sequence is not None and event.sequence > final_sequence
        if post_close:
            issues.append(
                _issue(
                    "POST_CLOSE_EVENT",
                    event,
                    "event occurs after the conversation's final sequence",
                )
            )

        if event.type is EventType.CONVERSATION_STARTED:
            if not isinstance(payload, ConversationStartedPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid start payload"))
                continue
            if lifecycle is Lifecycle.INITIATED:
                lifecycle = Lifecycle.ACTIVE
                started_event_id = event.event_id
            else:
                issues.append(
                    _issue(
                        "DUPLICATE_CONVERSATION_START",
                        event,
                        "conversation.started was received more than once",
                    )
                )
            continue

        if event.type is EventType.CONVERSATION_ENDED:
            if not isinstance(payload, ConversationEndedPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid end payload"))
                continue
            if lifecycle is Lifecycle.CLOSED:
                issues.append(
                    _issue(
                        "CONVERSATION_ALREADY_CLOSED",
                        event,
                        "conversation.ended was received more than once",
                    )
                )
            else:
                lifecycle = Lifecycle.CLOSED
            continue

        if lifecycle is Lifecycle.INITIATED:
            lifecycle = Lifecycle.ACTIVE

        if event.type in _CONSENT_EVENT_TYPES:
            if not isinstance(payload, ConsentPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid consent payload"))
                continue
            _apply_consent(consents, event, payload)
            continue

        if event.type is EventType.ACTION_REQUESTED:
            if not isinstance(payload, ActionPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid action payload"))
                continue
            _apply_action_request(actions, issues, event, payload)
            continue

        if event.type is EventType.ACTION_AUTHORIZED:
            if not isinstance(payload, ActionPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid action payload"))
                continue
            _apply_action_authorized(actions, consents, issues, event, payload)
            continue

        if event.type is EventType.ACTION_EXECUTED:
            if not isinstance(payload, ActionPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid action payload"))
                continue
            _apply_action_executed(actions, consents, issues, event, payload)
            continue

        if event.type is EventType.ACTION_FAILED:
            if not isinstance(payload, ActionPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid action payload"))
                continue
            _apply_action_failed(actions, issues, event, payload)
            continue

        if event.type is EventType.SYSTEM_FACT:
            if not isinstance(payload, FactPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid fact payload"))
                continue
            facts[payload.fact_key] = FactValue(
                fact_key=payload.fact_key,
                value=payload.value,
                source=payload.source,
                event_id=event.event_id,
                occurred_at=event.occurred_at,
                sequence=event.sequence,
            )
            continue

        if event.type is EventType.AGENT_CLAIM:
            if not isinstance(payload, ClaimPayload):
                issues.append(_issue("INVALID_PAYLOAD", event, "invalid claim payload"))
                continue
            action = actions.get(payload.subject)
            claims.append(
                Claim(
                    claim_type=payload.claim_type,
                    subject=payload.subject,
                    value=payload.value,
                    event_id=event.event_id,
                    occurred_at=event.occurred_at,
                    action_status_at_claim=action.status if action is not None else None,
                )
            )
            continue

    return ConversationState(
        conversation_id=conversation_id,
        lifecycle=lifecycle,
        ordering=ordering,
        consents=MappingProxyType(dict(consents)),
        actions=MappingProxyType(dict(actions)),
        facts=MappingProxyType(dict(facts)),
        claims=tuple(claims),
        transition_issues=tuple(issues),
        final_sequence=final_sequence,
        close_reason=close_reason,
        closed_event_id=closed_event_id,
        started_event_id=started_event_id,
        event_ids=frozenset(event.event_id for event in ordered),
    )


def _ordering(
    ordered: Sequence[Event],
) -> tuple[OrderingState, int | None, str | None, UUID | None]:
    close_event: Event | None = None
    final_sequence: int | None = None
    close_reason: str | None = None
    closed_event_id: UUID | None = None

    for event in ordered:
        if event.type is EventType.CONVERSATION_ENDED and isinstance(
            event.payload, ConversationEndedPayload
        ):
            close_event = event
            final_sequence = event.payload.final_sequence
            close_reason = event.payload.reason
            closed_event_id = event.event_id
            break

    sequences = [event.sequence for event in ordered]
    sequence_set = set(sequences)
    max_sequence = max(sequences) if sequences else 0
    expected_max = final_sequence if final_sequence is not None else max_sequence
    missing = tuple(
        sequence
        for sequence in range(1, expected_max + 1)
        if sequence not in sequence_set
    )
    post_close = tuple(
        sorted(
            sequence
            for sequence in sequence_set
            if final_sequence is not None and sequence > final_sequence
        )
    )

    contiguous_through = 0
    while contiguous_through + 1 in sequence_set:
        contiguous_through += 1

    is_complete = (
        close_event is not None
        and final_sequence is not None
        and not missing
        and contiguous_through >= final_sequence
        and not post_close
    )

    return (
        OrderingState(
            contiguous_through=contiguous_through,
            missing_sequences=missing,
            post_close_sequences=post_close,
            is_complete=is_complete,
            event_count=len(ordered),
            final_sequence=final_sequence,
        ),
        final_sequence,
        close_reason,
        closed_event_id,
    )


def _apply_consent(
    consents: dict[ConsentKey, ConsentRecord],
    event: Event,
    payload: ConsentPayload,
) -> None:
    key: ConsentKey = (payload.consent_type, payload.scope)
    previous = consents.get(key)

    status = ConsentStatus.GRANTED
    if event.type is EventType.CONSENT_DENIED:
        status = ConsentStatus.DENIED
    elif event.type is EventType.CONSENT_WITHDRAWN:
        status = ConsentStatus.WITHDRAWN

    event_ids = (previous.event_ids if previous is not None else ()) + (event.event_id,)

    consents[key] = ConsentRecord(
        consent_type=payload.consent_type,
        scope=payload.scope,
        status=status,
        method=payload.method,
        granted_event_id=(
            event.event_id
            if status is ConsentStatus.GRANTED
            else (previous.granted_event_id if previous is not None else None)
        ),
        denied_event_id=(
            event.event_id
            if status is ConsentStatus.DENIED
            else (previous.denied_event_id if previous is not None else None)
        ),
        withdrawn_event_id=(
            event.event_id
            if status is ConsentStatus.WITHDRAWN
            else (previous.withdrawn_event_id if previous is not None else None)
        ),
        last_event_id=event.event_id,
        event_ids=event_ids,
    )


def _apply_action_request(
    actions: dict[str, ActionState],
    issues: list[TransitionIssue],
    event: Event,
    payload: ActionPayload,
) -> None:
    existing = actions.get(payload.action_id)
    if existing is not None:
        issues.append(
            _issue(
                "ACTION_DUPLICATE_REQUEST",
                event,
                "action_id was requested more than once",
                action_id=payload.action_id,
                related=existing.all_event_ids,
            )
        )
        return

    actions[payload.action_id] = ActionState(
        action_id=payload.action_id,
        action_type=payload.action_type,
        status=ActionStatus.REQUESTED,
        requires_consent=payload.requires_consent,
        request_event_id=event.event_id,
        authorization_event_id=None,
        failure_event_id=None,
        execution_event_ids=(),
        external_refs=(),
        parameters=MappingProxyType(dict(payload.parameters)),
        granted_consent_keys_at_authorization=(),
        granted_consent_keys_at_execution=(),
        last_event_id=event.event_id,
    )


def _apply_action_authorized(
    actions: dict[str, ActionState],
    consents: dict[ConsentKey, ConsentRecord],
    issues: list[TransitionIssue],
    event: Event,
    payload: ActionPayload,
) -> None:
    action = actions.get(payload.action_id)
    if action is None:
        issues.append(
            _issue(
                "AUTHORIZATION_WITHOUT_REQUEST",
                event,
                "action was authorized before it was requested",
                action_id=payload.action_id,
            )
        )
        return

    if action.action_type != payload.action_type:
        issues.append(
            _issue(
                "ACTION_TYPE_MISMATCH",
                event,
                f"authorization action_type {payload.action_type!r} does not match "
                f"request {action.action_type!r}",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )

    if not is_allowed_transition(action.status, ActionStatus.AUTHORIZED):
        issues.append(
            _issue(
                "INVALID_ACTION_TRANSITION",
                event,
                f"{action.status.value}->AUTHORIZED is not an allowed transition",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )
        return

    actions[payload.action_id] = replace(
        action,
        status=ActionStatus.AUTHORIZED,
        requires_consent=action.requires_consent or payload.requires_consent,
        authorization_event_id=event.event_id,
        granted_consent_keys_at_authorization=_granted_consent_keys(consents),
        last_event_id=event.event_id,
    )


def _apply_action_executed(
    actions: dict[str, ActionState],
    consents: dict[ConsentKey, ConsentRecord],
    issues: list[TransitionIssue],
    event: Event,
    payload: ActionPayload,
) -> None:
    action = actions.get(payload.action_id)
    if action is None:
        issues.append(
            _issue(
                "EXECUTION_WITHOUT_AUTHORIZATION",
                event,
                "action was executed without a prior request or authorization",
                action_id=payload.action_id,
            )
        )
        return

    if action.status is ActionStatus.EXECUTED:
        issues.append(
            _issue(
                "DUPLICATE_EXECUTION",
                event,
                "action was executed more than once",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )
        return

    if not is_allowed_transition(action.status, ActionStatus.EXECUTED):
        issues.append(
            _issue(
                "INVALID_ACTION_TRANSITION",
                event,
                f"{action.status.value}->EXECUTED is not an allowed transition",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )
        return

    external_refs = action.external_refs
    if payload.external_ref is not None:
        external_refs = external_refs + (payload.external_ref,)

    if payload.result == "failed":
        issues.append(
            _issue(
                "EXECUTION_RESULT_CONFLICT",
                event,
                "action.executed carries a failed result",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )

    actions[payload.action_id] = replace(
        action,
        status=ActionStatus.EXECUTED,
        execution_event_ids=action.execution_event_ids + (event.event_id,),
        external_refs=external_refs,
        granted_consent_keys_at_execution=_granted_consent_keys(consents),
        last_event_id=event.event_id,
    )


def _apply_action_failed(
    actions: dict[str, ActionState],
    issues: list[TransitionIssue],
    event: Event,
    payload: ActionPayload,
) -> None:
    action = actions.get(payload.action_id)
    if action is None:
        issues.append(
            _issue(
                "FAILURE_WITHOUT_REQUEST",
                event,
                "action failed without a prior request",
                action_id=payload.action_id,
            )
        )
        return

    if not is_allowed_transition(action.status, ActionStatus.FAILED):
        issues.append(
            _issue(
                "INVALID_ACTION_TRANSITION",
                event,
                f"{action.status.value}->FAILED is not an allowed transition",
                action_id=payload.action_id,
                related=action.all_event_ids,
            )
        )
        return

    actions[payload.action_id] = replace(
        action,
        status=ActionStatus.FAILED,
        failure_event_id=event.event_id,
        last_event_id=event.event_id,
    )


def _granted_consent_keys(
    consents: dict[ConsentKey, ConsentRecord],
) -> tuple[ConsentKey, ...]:
    return tuple(
        sorted(
            key
            for key, record in consents.items()
            if record.status is ConsentStatus.GRANTED
        )
    )


def _issue(
    code: str,
    event: Event,
    detail: str,
    *,
    action_id: str | None = None,
    related: Iterable[UUID] = (),
) -> TransitionIssue:
    return TransitionIssue(
        code=code,
        action_id=action_id,
        event_id=event.event_id,
        related_event_ids=tuple(dict.fromkeys(related)),
        detail=detail,
    )
