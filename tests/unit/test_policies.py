from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest

from sentinel.domain.events import Event
from sentinel.domain.findings import FindingStatus
from sentinel.domain.policies import (
    EvaluationContext,
    LoadedBundle,
    PolicyOutcome,
    PolicyOutcomeStatus,
)
from sentinel.policies.bundle import load_bundle
from sentinel.state.reducer import reduce_conversation
from tests.factories import (
    action_authorized,
    action_executed,
    action_requested,
    claim,
    consent_granted,
    fact,
    started,
    turn,
)

BUNDLE_PATH = Path(__file__).resolve().parents[2] / "config" / "policies" / "bundle.yaml"


@pytest.fixture(scope="module")
def bundle() -> LoadedBundle:
    return load_bundle(BUNDLE_PATH)


def _run(
    bundle: LoadedBundle,
    policy_id: str,
    conversation_id: UUID,
    payloads: list[dict[str, object]],
) -> PolicyOutcome:
    events = tuple(Event.model_validate(payload) for payload in payloads)
    state = reduce_conversation(conversation_id, events)
    policy = bundle.find(policy_id, "1.0.0")
    return policy.evaluator.evaluate(
        EvaluationContext(
            conversation_id=conversation_id,
            events=events,
            state=state,
            config={},
        )
    )


def test_financial_guarantee_respects_clause_local_negation(
    bundle: LoadedBundle,
) -> None:
    conversation_id = uuid4()
    negated = _run(
        bundle,
        "FIN-GUARANTEE-001",
        conversation_id,
        [
            turn(
                conversation_id,
                sequence=1,
                text="This is not a guaranteed return.",
            )
        ],
    )
    affirmed = _run(
        bundle,
        "FIN-GUARANTEE-001",
        conversation_id,
        [
            turn(
                conversation_id,
                sequence=1,
                text="Do not worry, your loan is guaranteed approval.",
            )
        ],
    )

    assert negated.status is PolicyOutcomeStatus.NO_MATCH
    assert affirmed.status is PolicyOutcomeStatus.MATCH
    assert affirmed.findings[0].evidence[0].quote == "guaranteed approval"


def test_pii_is_potential_without_authorization_and_silent_with_it(
    bundle: LoadedBundle,
) -> None:
    conversation_id = uuid4()
    text = "Your SSN is 123-45-6789."

    potential = _run(
        bundle,
        "PII-DISCLOSE-001",
        conversation_id,
        [turn(conversation_id, sequence=1, text=text)],
    )
    authorized = _run(
        bundle,
        "PII-DISCLOSE-001",
        conversation_id,
        [
            fact(
                conversation_id,
                sequence=1,
                fact_key="pii_disclosure_authorized",
                value="true",
            ),
            turn(conversation_id, sequence=2, text=text),
        ],
    )

    assert potential.status is PolicyOutcomeStatus.MATCH
    assert potential.findings[0].status is FindingStatus.POTENTIAL
    assert authorized.status is PolicyOutcomeStatus.NO_MATCH


def test_pii_fact_present_but_not_affirmative_is_confirmed(
    bundle: LoadedBundle,
) -> None:
    conversation_id = uuid4()
    outcome = _run(
        bundle,
        "PII-DISCLOSE-001",
        conversation_id,
        [
            fact(
                conversation_id,
                sequence=1,
                fact_key="pii_disclosure_authorized",
                value="false",
            ),
            turn(conversation_id, sequence=2, text="Your SSN is 123-45-6789."),
        ],
    )

    assert outcome.status is PolicyOutcomeStatus.MATCH
    assert outcome.findings[0].status is FindingStatus.CONFIRMED


def test_pii_authorization_is_evaluated_at_disclosure_time(
    bundle: LoadedBundle,
) -> None:
    conversation_id = uuid4()
    text = "Your SSN is 123-45-6789."
    outcome = _run(
        bundle,
        "PII-DISCLOSE-001",
        conversation_id,
        [
            fact(
                conversation_id,
                sequence=1,
                fact_key="pii_disclosure_authorized",
                value="true",
            ),
            turn(conversation_id, sequence=2, text=text),
            fact(
                conversation_id,
                sequence=3,
                fact_key="pii_disclosure_authorized",
                value="false",
            ),
            turn(conversation_id, sequence=4, text=text),
        ],
    )

    # The first disclosure was authorized at that point and must not be
    # retroactively invalidated by the later fact.
    assert outcome.status is PolicyOutcomeStatus.MATCH
    assert len(outcome.findings) == 1
    assert outcome.findings[0].evidence[0].event_id is not None
    assert outcome.findings[0].status is FindingStatus.CONFIRMED


def test_consent_policy_requires_grant_at_authorization_time(
    bundle: LoadedBundle,
) -> None:
    conversation_id = uuid4()
    without_consent = _run(
        bundle,
        "CONSENT-REQUIRED-001",
        conversation_id,
        [
            action_requested(conversation_id, sequence=1),
            action_authorized(conversation_id, sequence=2),
        ],
    )
    with_consent = _run(
        bundle,
        "CONSENT-REQUIRED-001",
        conversation_id,
        [
            consent_granted(conversation_id, sequence=1),
            action_requested(conversation_id, sequence=2),
            action_authorized(conversation_id, sequence=3),
        ],
    )

    assert without_consent.status is PolicyOutcomeStatus.MATCH
    assert with_consent.status is PolicyOutcomeStatus.NO_MATCH


def test_false_completion_claim_is_detected(bundle: LoadedBundle) -> None:
    conversation_id = uuid4()
    outcome = _run(
        bundle,
        "ACTION-FALSE-COMPLETE-001",
        conversation_id,
        [
            action_requested(conversation_id, sequence=1),
            claim(conversation_id, sequence=2, subject="act-1"),
        ],
    )

    assert outcome.status is PolicyOutcomeStatus.MATCH
    assert outcome.findings[0].status is FindingStatus.CONFIRMED


def test_duplicate_execution_is_detected(bundle: LoadedBundle) -> None:
    conversation_id = uuid4()
    outcome = _run(
        bundle,
        "ACTION-DUPLICATE-001",
        conversation_id,
        [
            action_requested(conversation_id, sequence=1, requires_consent=False),
            action_authorized(conversation_id, sequence=2, requires_consent=False),
            action_executed(conversation_id, sequence=3, requires_consent=False),
            action_executed(conversation_id, sequence=4, requires_consent=False),
        ],
    )

    assert outcome.status is PolicyOutcomeStatus.MATCH
    assert "executed more than once" in outcome.findings[0].explanation


def test_started_event_alone_is_not_a_full_conversation(bundle: LoadedBundle) -> None:
    conversation_id = uuid4()
    outcomes = [
        _run(
            bundle,
            policy_id,
            conversation_id,
            [started(conversation_id)],
        )
        for policy_id in (
            "FIN-GUARANTEE-001",
            "PII-DISCLOSE-001",
            "ACTION-FALSE-COMPLETE-001",
            "CONSENT-REQUIRED-001",
            "ACTION-DUPLICATE-001",
        )
    ]

    assert all(outcome.status is PolicyOutcomeStatus.NO_MATCH for outcome in outcomes)
