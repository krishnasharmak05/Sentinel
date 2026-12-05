"""Seed the configured SQLite database with deterministic synthetic conversations.

Usage: ``uv run scripts/seed_demo.py``.
The command is idempotent: rerunning it replays the same event IDs and does not
create duplicate events. Start Sentinel separately to process the outbox.
"""

from __future__ import annotations

from sentinel.evaluation.dataset import evaluation_cases
from sentinel.ingestion.service import IngestionService
from sentinel.persistence.db import Database
from sentinel.settings import Settings


def main() -> None:
    settings = Settings()
    if not settings.is_sqlite:
        raise SystemExit("The demo seeder supports SQLite only.")

    database = Database(
        settings.database_url,
        sqlite_busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
    database.initialize()
    ingestion = IngestionService(database, settings)
    ingested = 0
    duplicates = 0
    try:
        for case in evaluation_cases():
            for event in case.events:
                result = ingestion.ingest(event)
                if result.duplicate:
                    duplicates += 1
                else:
                    ingested += 1
    finally:
        database.dispose()

    print(
        f"Seeded {len(evaluation_cases())} conversations "
        f"({ingested} new events, {duplicates} duplicates) into "
        f"{settings.database_url}"
    )


if __name__ == "__main__":
    main()
