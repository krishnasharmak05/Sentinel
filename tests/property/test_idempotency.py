from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st
from sqlalchemy import func, select

from sentinel.domain.events import Event
from sentinel.ingestion.service import IngestionService
from sentinel.persistence.db import Database
from sentinel.persistence.schema import events
from sentinel.settings import Settings
from tests.factories import turn


@pytest.fixture(scope="module")
def database() -> Iterator[Database]:
    database = Database(
        "sqlite+pysqlite:///:memory:",
        sqlite_busy_timeout_ms=1_000,
    )
    database.initialize()
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture(scope="module")
def service(database: Database) -> IngestionService:
    return IngestionService(
        database,
        Settings(
            environment="test",
            database_url="sqlite+pysqlite:///:memory:",
            max_events_per_conversation=100,
            max_transcript_chars=10_000,
            max_event_bytes=32_768,
        ),
    )


@hypothesis_settings(max_examples=25, deadline=None)
@given(text=st.text(min_size=1, max_size=100))
def test_repeated_ingestion_is_idempotent(
    database: Database,
    service: IngestionService,
    text: str,
) -> None:
    conversation_id = uuid4()
    event_id = uuid4()
    event = Event.model_validate(
        turn(
            conversation_id,
            sequence=1,
            text=text,
            event_id=event_id,
        )
    )

    first = service.ingest(event)
    second = service.ingest(event)

    assert first.duplicate is False
    assert second.duplicate is True

    with database.read() as conn:
        count = conn.execute(
            select(func.count())
            .select_from(events)
            .where(events.c.conversation_id == str(conversation_id))
        ).scalar_one()

    assert count == 1
