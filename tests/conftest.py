from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sentinel.api.app import create_app
from sentinel.settings import Settings


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": f"sqlite+pysqlite:///{(tmp_path / 'sentinel-test.db').as_posix()}",
        "api_key": None,
        "sqlite_busy_timeout_ms": 5_000,
        "max_event_bytes": 32_768,
        "max_batch_size": 10,
        "max_events_per_conversation": 100,
        "max_transcript_chars": 10_000,
        "verification_on_ingest": True,
        "verification_worker_enabled": False,
        "semantic_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
