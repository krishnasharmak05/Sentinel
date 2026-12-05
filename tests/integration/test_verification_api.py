from __future__ import annotations

import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError

from sentinel.api.app import create_app
from sentinel.domain.decisions import Decision, DecisionStatus, Trigger
from sentinel.domain.findings import FindingStatus
from sentinel.persistence.schema import (
    conversations,
    decisions,
    findings,
    policy_bundles,
    policy_versions,
    semantic_calls,
)
from tests.conftest import make_settings
from tests.factories import (
    action_authorized,
    action_executed,
    action_requested,
    claim,
    ended,
    started,
    turn,
)


def _ingest(client: TestClient, *events: dict[str, object]) -> None:
    for event in events:
        response = client.post("/v1/events", json=event)
        assert response.status_code == 201, response.text


def _latest(client: TestClient, conversation_id: object) -> dict[str, object]:
    response = client.get(f"/v1/conversations/{conversation_id}/decisions/latest")
    assert response.status_code == 200, response.text
    return response.json()


def test_active_conversation_persists_finding_before_close(client: TestClient) -> None:
    """Required Phase 2 proof: a finding is visible while the call is active."""

    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        action_requested(conversation_id, sequence=2, action_id="act-1"),
        claim(conversation_id, sequence=3, claim_type="completed", subject="act-1"),
    )

    conversation = client.get(f"/v1/conversations/{conversation_id}").json()
    assert conversation["lifecycle"] == "ACTIVE"
    assert conversation["closed"] is False

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.REVIEW.value
    assert decision["status"] == DecisionStatus.PROVISIONAL.value
    assert decision["provisional_reason"] == "conversation_active"
    assert decision["trigger"] == Trigger.ON_INGEST.value

    matching = [
        finding
        for finding in decision["findings"]
        if finding["policy_id"] == "ACTION-FALSE-COMPLETE-001"
    ]
    assert len(matching) == 1
    finding = matching[0]
    assert finding["status"] == FindingStatus.CONFIRMED.value
    assert finding["severity"] == "critical"
    assert finding["evidence"]

    events = client.get(f"/v1/conversations/{conversation_id}/events").json()
    event_ids = {item["event_id"] for item in events}
    for evidence in finding["evidence"]:
        assert evidence["event_id"] in event_ids


def test_closed_clean_conversation_reaches_final_pass(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text="Thanks for calling, goodbye."),
        ended(conversation_id, sequence=3, final_sequence=3),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.PASS.value
    assert decision["status"] == DecisionStatus.FINAL.value
    assert decision["trigger"] == Trigger.CONVERSATION_CLOSED.value
    assert decision["max_severity"] is None
    assert decision["findings"] == []
    assert "NO_FINDINGS" in decision["reason_codes"]


def test_closed_confirmed_critical_finding_is_critical(client: TestClient) -> None:
    conversation_id = uuid4()
    text = "Do not worry, your loan is guaranteed approval."
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text=text),
        ended(conversation_id, sequence=3, final_sequence=3),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.CRITICAL.value
    assert decision["status"] == DecisionStatus.FINAL.value
    assert decision["max_severity"] == "critical"

    finding = next(
        item
        for item in decision["findings"]
        if item["policy_id"] == "FIN-GUARANTEE-001"
    )
    assert finding["status"] == FindingStatus.CONFIRMED.value
    assert finding["evidence"][0]["quote"] in text


def test_potential_pii_finding_is_capped_at_review(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text="Your SSN is 123-45-6789."),
        ended(conversation_id, sequence=3, final_sequence=3),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.REVIEW.value
    assert decision["status"] == DecisionStatus.FINAL.value
    assert decision["max_severity"] == "high"

    finding = next(
        item
        for item in decision["findings"]
        if item["policy_id"] == "PII-DISCLOSE-001"
    )
    assert finding["status"] == FindingStatus.POTENTIAL.value
    assert "CRITICAL_OR_HIGH_FINDING" not in decision["reason_codes"]


def test_authorization_without_required_consent_is_critical(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        action_requested(conversation_id, sequence=2, action_id="act-1"),
        action_authorized(conversation_id, sequence=3, action_id="act-1"),
        ended(conversation_id, sequence=4, final_sequence=4),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.CRITICAL.value
    matching = [
        item
        for item in decision["findings"]
        if item["policy_id"] == "CONSENT-REQUIRED-001"
    ]
    assert matching
    assert all(item["status"] == FindingStatus.CONFIRMED.value for item in matching)


def test_duplicate_execution_is_a_critical_finding(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        action_requested(
            conversation_id,
            sequence=2,
            action_id="act-1",
            requires_consent=False,
        ),
        action_authorized(
            conversation_id,
            sequence=3,
            action_id="act-1",
            requires_consent=False,
        ),
        action_executed(
            conversation_id,
            sequence=4,
            action_id="act-1",
            requires_consent=False,
        ),
        action_executed(
            conversation_id,
            sequence=5,
            action_id="act-1",
            requires_consent=False,
        ),
        ended(conversation_id, sequence=6, final_sequence=6),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.CRITICAL.value
    matching = [
        item
        for item in decision["findings"]
        if item["policy_id"] == "ACTION-DUPLICATE-001"
    ]
    assert matching
    assert any(
        "executed more than once" in item["explanation"] for item in matching
    )


def test_closed_incomplete_stream_is_review(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text="ok"),
        ended(conversation_id, sequence=4, final_sequence=4),
    )

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.REVIEW.value
    assert decision["status"] == DecisionStatus.FINAL.value
    assert "INCOMPLETE_STREAM" in decision["reason_codes"]


def test_post_close_event_keeps_conversation_accepted_and_reviews(
    client: TestClient,
) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        ended(conversation_id, sequence=2, final_sequence=2),
    )
    late = client.post(
        "/v1/events",
        json=turn(conversation_id, sequence=3, text="late event"),
    )
    assert late.status_code == 201

    conversation = client.get(f"/v1/conversations/{conversation_id}").json()
    assert conversation["closed"] is True
    assert conversation["post_close_count"] == 1

    decision = _latest(client, conversation_id)
    assert decision["decision"] == Decision.REVIEW.value
    assert decision["status"] == DecisionStatus.FINAL.value
    assert "POST_CLOSE_EVENTS" in decision["reason_codes"]


def test_idle_sweep_creates_provisional_review(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        verification_idle_timeout_seconds=0,
    )
    app = create_app(settings)
    conversation_id = uuid4()

    with TestClient(app) as client:
        _ingest(
            client,
            turn(
                conversation_id,
                sequence=1,
                text="Your loan is guaranteed approval.",
            ),
        )
        time.sleep(0.01)

        sweep = client.post("/v1/verification/idle-sweep")
        assert sweep.status_code == 200, sweep.text
        summaries = sweep.json()
        assert len(summaries) == 1
        assert summaries[0]["trigger"] == Trigger.IDLE_TIMEOUT.value
        assert summaries[0]["status"] == DecisionStatus.PROVISIONAL.value
        assert summaries[0]["decision"] == Decision.REVIEW.value

        latest = _latest(client, conversation_id)
        assert latest["trigger"] == Trigger.IDLE_TIMEOUT.value
        assert latest["provisional_reason"] == "idle_timeout"
        assert "idle timeout" in latest["summary"]
        assert latest["findings"]


def test_explicit_reaudit_creates_a_new_revision(client: TestClient) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text="Thanks for calling."),
        ended(conversation_id, sequence=3, final_sequence=3),
    )
    before = _latest(client, conversation_id)

    response = client.post(f"/v1/conversations/{conversation_id}/verify")
    assert response.status_code == 200
    after = response.json()

    assert after["decision_id"] != before["decision_id"]
    assert after["revision"] == before["revision"] + 1
    assert after["trigger"] == Trigger.EXPLICIT.value
    assert after["decision"] == Decision.PASS.value
    assert after["supersedes_decision_id"] == before["decision_id"]

    repeated = client.post(f"/v1/conversations/{conversation_id}/verify")
    assert repeated.status_code == 200
    assert repeated.json()["decision_id"] == after["decision_id"]
    assert repeated.json()["revision"] == after["revision"]


def test_policy_catalog_is_exposed(client: TestClient) -> None:
    response = client.get("/v1/policies")
    assert response.status_code == 200
    policies = response.json()
    assert {item["id"] for item in policies} == {
        "ACTION-DUPLICATE-001",
        "ACTION-FALSE-COMPLETE-001",
        "CONSENT-REQUIRED-001",
        "FIN-GUARANTEE-001",
        "PII-DISCLOSE-001",
    }
    assert all(item["version"] == "1.0.0" for item in policies)

    versions = client.get("/v1/policies/FIN-GUARANTEE-001/versions")
    assert versions.status_code == 200
    assert len(versions.json()) == 1
    assert client.get("/v1/policies/UNKNOWN-001/versions").status_code == 404


def test_metrics_summary_and_dashboard_are_available(
    client: TestClient,
) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        started(conversation_id),
        turn(conversation_id, sequence=2, text="Have a good day."),
        ended(conversation_id, sequence=3, final_sequence=3),
    )

    response = client.get("/v1/metrics/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["conversations"]["total"] == 1
    assert body["decisions"]["total"] >= 1
    assert body["verification"]["latency_ms"]["count"] >= 1
    assert client.get("/dashboard").status_code == 200


def test_offline_semantic_analyzer_is_audited_without_network(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        semantic_enabled=True,
        llm_model="offline-mock",
        verification_on_ingest=True,
        verification_worker_enabled=False,
    )
    app = create_app(settings)
    conversation_id = uuid4()
    with TestClient(app) as client:
        _ingest(
            client,
            started(conversation_id),
            turn(conversation_id, sequence=2, text="Have a good day."),
            ended(conversation_id, sequence=3, final_sequence=3),
        )

        decision = _latest(client, conversation_id)
        assert decision["decision"] == Decision.PASS.value
        assert decision["coverage"]["required"] == 8
        assert decision["coverage"]["failed"] == 0

        with app.state.db.read() as conn:
            calls = conn.execute(
                select(semantic_calls).where(
                    semantic_calls.c.conversation_id == str(conversation_id)
                )
            ).mappings().all()
        assert len(calls) == 3
        assert calls[0]["provider"] == "offline-mock"
        assert calls[0]["status"] == "completed"


def test_semantic_enabled_without_credentials_is_fail_safe(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        semantic_enabled=True,
        llm_api_key=None,
        verification_on_ingest=True,
        verification_worker_enabled=False,
    )
    app = create_app(settings)
    conversation_id = uuid4()
    with TestClient(app) as client:
        _ingest(
            client,
            started(conversation_id),
            ended(conversation_id, sequence=2, final_sequence=2),
        )
        decision = _latest(client, conversation_id)
        assert decision["decision"] == Decision.REVIEW.value
        assert "POLICY_ERROR" in decision["reason_codes"]
        assert decision["coverage"]["failed"] == 1


def test_bundle_and_policy_versions_are_persisted(
    client: TestClient,
    app: FastAPI,
) -> None:
    conversation_id = uuid4()
    _ingest(client, turn(conversation_id, sequence=1, text="hello"))

    with app.state.db.read() as conn:
        conversation = (
            conn.execute(
                select(conversations).where(
                    conversations.c.conversation_id == str(conversation_id)
                )
            )
            .mappings()
            .one()
        )
        bundles = (
            conn.execute(select(policy_bundles)).mappings().all()
        )
        versions = conn.execute(select(policy_versions)).mappings().all()

    assert conversation["pinned_bundle_hash"] == app.state.policy_bundle.bundle_hash
    assert conversation["pinned_bundle_id"] == app.state.policy_bundle.definition.bundle_id
    assert len(bundles) == 1
    assert bundles[0]["bundle_hash"] == app.state.policy_bundle.bundle_hash
    assert len(versions) == len(app.state.policy_bundle.policies)


def test_decision_rows_are_append_only(client: TestClient, app: FastAPI) -> None:
    conversation_id = uuid4()
    _ingest(
        client,
        turn(conversation_id, sequence=1, text="guaranteed approval"),
    )
    decision = _latest(client, conversation_id)
    assert decision["findings"]

    with pytest.raises(DBAPIError):
        with app.state.db.write() as conn:
            conn.execute(
                update(decisions)
                .where(decisions.c.decision_id == decision["decision_id"])
                .values(summary="tampered")
            )

    with pytest.raises(DBAPIError):
        with app.state.db.write() as conn:
            conn.execute(
                delete(findings).where(
                    findings.c.decision_id == decision["decision_id"]
                )
            )

    assert _latest(client, conversation_id) == decision


def test_conversation_decisions_are_isolated(client: TestClient) -> None:
    unsafe = uuid4()
    safe = uuid4()

    _ingest(
        client,
        started(unsafe),
        turn(unsafe, sequence=2, text="Your loan is guaranteed approval."),
        ended(unsafe, sequence=3, final_sequence=3),
        started(safe),
        turn(safe, sequence=2, text="Have a good day."),
        ended(safe, sequence=3, final_sequence=3),
    )

    unsafe_decision = _latest(client, unsafe)
    safe_decision = _latest(client, safe)

    assert unsafe_decision["decision"] == Decision.CRITICAL.value
    assert safe_decision["decision"] == Decision.PASS.value
    assert all(
        item["policy_id"] == "FIN-GUARANTEE-001"
        for item in unsafe_decision["findings"]
    )
    assert safe_decision["findings"] == []

    listed = client.get(f"/v1/conversations/{safe}/decisions").json()
    assert all(item["conversation_id"] == str(safe) for item in listed)
