from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from sentinel.persistence.schema import verification_jobs
from tests.conftest import make_settings
from tests.factories import turn


def test_outbox_worker_claims_and_completes_pending_job(tmp_path) -> None:
    settings = make_settings(
        tmp_path,
        verification_on_ingest=False,
        verification_worker_enabled=False,
    )
    from sentinel.api.app import create_app

    app = create_app(settings)
    conversation_id = uuid4()
    with TestClient(app) as client:
        response = client.post(
            "/v1/events",
            json=turn(
                conversation_id,
                sequence=1,
                text="Your loan is guaranteed approval.",
            ),
        )
        assert response.status_code == 201

        worker = app.state.verification_worker
        assert worker.run_once() is True

        decision = client.get(
            f"/v1/conversations/{conversation_id}/decisions/latest"
        )
        assert decision.status_code == 200
        assert decision.json()["status"] == "provisional"

        with app.state.db.read() as conn:
            job = conn.execute(
                select(verification_jobs).where(
                    verification_jobs.c.conversation_id == str(conversation_id)
                )
            ).mappings().one()
        assert job["status"] == "completed"
        assert job["lease_owner"] is None
        assert job["lease_until"] is None


def test_enabled_worker_reports_running_readiness(tmp_path) -> None:
    settings = make_settings(
        tmp_path,
        verification_on_ingest=False,
        verification_worker_enabled=True,
        verification_worker_poll_seconds=0.01,
    )
    from sentinel.api.app import create_app

    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/readyz")
        assert response.status_code == 200
        assert response.json()["worker"] == "running"


def test_stale_running_job_is_reclaimed(tmp_path) -> None:
    settings = make_settings(
        tmp_path,
        verification_on_ingest=False,
    )
    from sentinel.api.app import create_app

    app = create_app(settings)
    conversation_id = uuid4()
    with TestClient(app) as client:
        assert (
            client.post(
                "/v1/events",
                json=turn(conversation_id, sequence=1, text="hello"),
            ).status_code
            == 201
        )
        worker = app.state.verification_worker
        now = worker.clock()
        with app.state.db.write() as conn:
            conn.execute(
                verification_jobs.update()
                .where(
                    verification_jobs.c.conversation_id == str(conversation_id)
                )
                .values(
                    status="running",
                    lease_owner="dead-worker",
                    lease_until=now,
                )
            )

        assert worker.run_once() is True
        with app.state.db.read() as conn:
            job = conn.execute(
                select(verification_jobs).where(
                    verification_jobs.c.conversation_id == str(conversation_id)
                )
            ).mappings().one()
        assert job["status"] == "completed"


def test_failed_worker_attempt_is_requeued_while_budget_remains(tmp_path, monkeypatch) -> None:
    settings = make_settings(
        tmp_path,
        verification_on_ingest=False,
        verification_worker_max_attempts=3,
    )
    from sentinel.api.app import create_app

    app = create_app(settings)
    conversation_id = uuid4()
    with TestClient(app) as client:
        assert (
            client.post(
                "/v1/events",
                json=turn(conversation_id, sequence=1, text="hello"),
            ).status_code
            == 201
        )

        def fail(*args, **kwargs):
            with app.state.db.write() as conn:
                conn.execute(
                    verification_jobs.update()
                    .where(
                        verification_jobs.c.conversation_id == str(conversation_id)
                    )
                    .values(status="failed", attempts=1)
                )
            raise RuntimeError("synthetic worker failure")

        monkeypatch.setattr(app.state.verification, "verify", fail)
        assert app.state.verification_worker.run_once() is True

        with app.state.db.read() as conn:
            job = conn.execute(
                select(verification_jobs).where(
                    verification_jobs.c.conversation_id == str(conversation_id)
                )
            ).mappings().one()
        assert job["status"] == "pending"
        assert job["attempts"] == 1
