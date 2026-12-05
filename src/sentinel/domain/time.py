"""UTC time helpers.

Deterministic verification must never read the wall clock directly. These
helpers are for ingestion receipts and for normalizing values read back from
SQLite, which does not preserve timezone information.
"""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
