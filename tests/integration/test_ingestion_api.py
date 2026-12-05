from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from sentinel.api.app import create_app
from sentinel.persistence.schema import (
    events,
    ingest_conflicts,
    schema_migrations,
    verification_jobs,
)
from tests.conftest import make_settings
from tests.factories import ended, started, turn


def test_health_and_readiness(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    readiness = client.get("/readyz")
    assert readiness.status_code == 200
    assert readiness.json()["database"] == "ok"


def test_ingest_and_read_conversation(client: TestClient) -> None:
    conversation_id = uuid4()

    first = client.post("/v1/events", json=started(conversation_id))
    assert first.status_code == 201
    assert first.json()["status"] == "accepted"
    assert first.json()["duplicate"] is False

    second = client.post("/v1/events", json=turn(conversation_id, sequence=2, text="hi"))
    assert second.status_code == 201

    conversation = client.get(f"/v1/conversations/{conversation_id}")
    assert conversation.status_code == 200
    body = conversation.json()
    assert body["event_count"] == 2
    assert body["last_sequence"] == 2
    assert body["contiguous_through"] == 2
    assert body["missing_sequences"] == []
    assert body["closed"] is False
    assert body["lifecycle"] == "ACTIVE"
    assert body["transcript_chars"] == 2

    records = client.get(f"/v1/conversations/{conversation_id}/events")
    assert records.status_code == 200
    assert [item["sequence"] for item in records.json()] == [1, 2]
    assert all(item["conversation_id"] == str(conversation_id) for item in records.json())


def test_duplicate_event_is_idempotent(client: TestClient, app: FastAPI) -> None:
    conversation_id = uuid4()
    event = turn(conversation_id, sequence=1, text="hello")

    first = client.post("/v1/events", json=event)
    assert first.status_code == 201
    first_body = first.json()

    second = client.post("/v1/events", json=event)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["duplicate"] is True
    assert second_body["status"] == "duplicate"
    assert second_body["received_at"] == first_body["received_at"]

    with app.state.db.read() as conn:
        event_count = conn.execute(
            select(func.count())
            .select_from(events)
            .where(events.c.conversation_id == str(conversation_id))
        ).scalar_one()
        requested_version = conn.execute(
            select(verification_jobs.c.requested_version).where(
                verification_jobs.c.conversation_id == str(conversation_id)
            )
        ).scalar_one()

    assert event_count == 1
    assert requested_version == 1


def test_event_id_conflict_is_rejected_and_recorded(
    client: TestClient,
    app: FastAPI,
) -> None:
    conversation_id = uuid4()
    event = turn(conversation_id, sequence=1, text="hello")
    assert client.post("/v1/events", json=event).status_code == 201

    conflicting = dict(event)
    conflicting["payload"] = {"kind": "turn", "text": "different"}
    response = client.post("/v1/events", json=conflicting)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EVENT_ID_CONFLICT"

    with app.state.db.read() as conn:
        conflicts = conn.execute(
            select(func.count())
            .select_from(ingest_conflicts)
            .where(ingest_conflicts.c.conversation_id == str(conversation_id))
        ).scalar_one()
    assert conflicts == 1


def test_sequence_conflict_is_rejected(client: TestClient) -> None:
    conversation_id = uuid4()
    assert client.post("/v1/events", json=turn(conversation_id, sequence=1)).status_code == 201

    conflict = client.post(
        "/v1/events",
        json=turn(conversation_id, sequence=1, text="different event"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "SEQUENCE_CONFLICT"


def test_out_of_order_events_are_accepted_and_gaps_are_visible(
    client: TestClient,
) -> None:
    conversation_id = uuid4()

    assert (
        client.post(
            "/v1/events",
            json=turn(conversation_id, sequence=2, text="two"),
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/events",
            json=turn(conversation_id, sequence=1, text="one"),
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/v1/events",
            json=turn(conversation_id, sequence=4, text="four"),
        ).status_code
        == 201
    )

    body = client.get(f"/v1/conversations/{conversation_id}").json()
    assert body["last_sequence"] == 4
    assert body["contiguous_through"] == 2
    assert body["missing_sequences"] == [3]
    assert body["event_count"] == 3

    assert (
        client.post(
            "/v1/events",
            json=turn(conversation_id, sequence=3, text="three"),
        ).status_code
        == 201
    )
    repaired = client.get(f"/v1/conversations/{conversation_id}").json()
    assert repaired["contiguous_through"] == 4
    assert repaired["missing_sequences"] == []


def test_close_with_gap_is_incomplete(client: TestClient) -> None:
    conversation_id = uuid4()

    assert client.post("/v1/events", json=started(conversation_id)).status_code == 201
    assert client.post("/v1/events", json=turn(conversation_id, sequence=2)).status_code == 201
    assert client.post(
        "/v1/events",
        json=ended(conversation_id, sequence=4, final_sequence=4),
    ).status_code == 201

    body = client.get(f"/v1/conversations/{conversation_id}").json()
    assert body["closed"] is True
    assert body["final_sequence"] == 4
    assert body["missing_sequences"] == [3]
    assert body["is_complete"] is False


def test_post_close_events_are_accepted_and_counted(client: TestClient) -> None:
    conversation_id = uuid4()

    assert client.post("/v1/events", json=started(conversation_id)).status_code == 201
    assert client.post(
        "/v1/events",
        json=ended(conversation_id, sequence=2, final_sequence=2),
    ).status_code == 201
    assert client.post("/v1/events", json=turn(conversation_id, sequence=3)).status_code == 201

    body = client.get(f"/v1/conversations/{conversation_id}").json()
    assert body["closed"] is True
    assert body["post_close_count"] == 1
    assert body["missing_sequences"] == []
    assert body["is_complete"] is True


def test_batch_ingestion_is_item_wise(client: TestClient) -> None:
    conversation_id = uuid4()
    valid = turn(conversation_id, sequence=1, text="one")
    duplicate = dict(valid)
    sequence_conflict = turn(conversation_id, sequence=1, text="two")
    invalid = {"schema_version": "1.0"}

    response = client.post(
        "/v1/events:batch",
        json={"events": [valid, duplicate, sequence_conflict, invalid]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 1
    assert body["duplicates"] == 1
    assert body["rejected"] == 2
    assert [item["status"] for item in body["results"]] == [
        "accepted",
        "duplicate",
        "rejected",
        "rejected",
    ]
    assert body["results"][2]["error"]["code"] == "SEQUENCE_CONFLICT"
    assert body["results"][3]["error"]["code"] == "VALIDATION_ERROR"


def test_batch_size_limit(client: TestClient) -> None:
    events_payload = [
        turn(uuid4(), sequence=1, text=f"event {index}") for index in range(11)
    ]
    response = client.post("/v1/events:batch", json={"events": events_payload})

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "BATCH_TOO_LARGE"


def test_api_key_is_required_when_configured(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, api_key="secret")
    app = create_app(settings)
    event = turn(uuid4(), sequence=1)

    with TestClient(app) as auth_client:
        unauthorized = auth_client.post("/v1/events", json=event)
        assert unauthorized.status_code == 401
        assert unauthorized.json()["error"]["code"] == "UNAUTHORIZED"

        authorized = auth_client.post(
            "/v1/events",
            json=event,
            headers={"X-API-Key": "secret"},
        )
        assert authorized.status_code == 201

        conversation_id = authorized.json()["conversation_id"]
        assert auth_client.get(f"/v1/conversations/{conversation_id}").status_code == 401
        assert (
            auth_client.get(
                f"/v1/conversations/{conversation_id}",
                headers={"X-API-Key": "secret"},
            ).status_code
            == 200
        )

        assert auth_client.get("/healthz").status_code == 200


def test_event_size_limit(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_event_bytes=500)
    app = create_app(settings)
    event = turn(uuid4(), sequence=1, text="x" * 1_000)

    with TestClient(app) as limited_client:
        response = limited_client.post("/v1/events", json=event)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "EVENT_TOO_LARGE"


def test_transcript_size_limit(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_transcript_chars=10)
    app = create_app(settings)
    event = turn(uuid4(), sequence=1, text="x" * 11)

    with TestClient(app) as limited_client:
        response = limited_client.post("/v1/events", json=event)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "TRANSCRIPT_TOO_LARGE"


def test_sequence_out_of_range(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_events_per_conversation=5)
    app = create_app(settings)
    event = turn(uuid4(), sequence=6)

    with TestClient(app) as limited_client:
        response = limited_client.post("/v1/events", json=event)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SEQUENCE_OUT_OF_RANGE"


def test_conversations_are_isolated(client: TestClient) -> None:
    conversation_a = uuid4()
    conversation_b = uuid4()
    shared_event_id = uuid4()

    first = turn(
        conversation_a,
        sequence=1,
        text="conversation a",
        event_id=shared_event_id,
    )
    second = turn(
        conversation_b,
        sequence=1,
        text="conversation b",
        event_id=shared_event_id,
    )

    assert client.post("/v1/events", json=first).status_code == 201
    assert client.post("/v1/events", json=second).status_code == 201

    body_a = client.get(f"/v1/conversations/{conversation_a}").json()
    body_b = client.get(f"/v1/conversations/{conversation_b}").json()
    assert body_a["event_count"] == 1
    assert body_b["event_count"] == 1

    events_a = client.get(f"/v1/conversations/{conversation_a}/events").json()
    events_b = client.get(f"/v1/conversations/{conversation_b}/events").json()
    assert [item["conversation_id"] for item in events_a] == [str(conversation_a)]
    assert [item["conversation_id"] for item in events_b] == [str(conversation_b)]


def test_read_endpoints_return_404_for_unknown_conversation(client: TestClient) -> None:
    unknown = uuid4()
    assert client.get(f"/v1/conversations/{unknown}").status_code == 404
    assert client.get(f"/v1/conversations/{unknown}/events").status_code == 404
    assert client.post(f"/v1/conversations/{unknown}/verify").status_code == 404


def test_event_pagination(client: TestClient) -> None:
    conversation_id = uuid4()
    for sequence in range(1, 4):
        assert client.post(
            "/v1/events",
            json=turn(conversation_id, sequence=sequence),
        ).status_code == 201

    response = client.get(
        f"/v1/conversations/{conversation_id}/events",
        params={"limit": 2, "offset": 1},
    )
    assert response.status_code == 200
    assert [item["sequence"] for item in response.json()] == [2, 3]


def test_malformed_event_uses_stable_error_envelope(client: TestClient) -> None:
    response = client.post("/v1/events", json={"bad": "data"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"]["errors"]


def test_verify_endpoint_runs_explicit_verification(client: TestClient) -> None:
    conversation_id = uuid4()
    assert client.post("/v1/events", json=turn(conversation_id, sequence=1)).status_code == 201

    response = client.post(f"/v1/conversations/{conversation_id}/verify")
    assert response.status_code == 200
    body = response.json()
    assert body["conversation_id"] == str(conversation_id)
    assert body["trigger"] == "explicit"
    assert body["status"] == "provisional"
    assert body["decision"] == "REVIEW"
    assert body["revision"] >= 1


def test_schema_migration_is_applied_once(client: TestClient, app: FastAPI) -> None:
    with app.state.db.read() as conn:
        versions = [
            row[0] for row in conn.execute(select(schema_migrations.c.version))
        ]

    assert versions == [1, 2, 3, 4]
    assert app.state.db.initialize() == []
