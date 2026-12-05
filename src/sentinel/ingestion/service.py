"""Idempotent event ingestion.

The service owns duplicate detection, sequence-conflict detection, admission
limits, and the conversation ordering projection. It does not evaluate policies
or call an LLM.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from sentinel.domain.errors import SentinelError
from sentinel.domain.events import (
    ConversationEndedPayload,
    Event,
    TurnPayload,
    canonical_event_json,
)
from sentinel.domain.time import ensure_utc, utcnow
from sentinel.persistence import repositories as repo
from sentinel.persistence.db import Database
from sentinel.settings import Settings

logger = logging.getLogger(__name__)

_CONFLICT_CODES = frozenset(
    {
        "EVENT_ID_CONFLICT",
        "SEQUENCE_CONFLICT",
        "CONCURRENT_INGEST_CONFLICT",
    }
)


@dataclass(frozen=True)
class IngestResult:
    event_id: UUID
    conversation_id: UUID
    sequence: int
    received_at: datetime
    duplicate: bool


class IngestionService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.database = database
        self.settings = settings
        self.clock = clock

    def ingest(self, event: Event) -> IngestResult:
        canonical = canonical_event_json(event)
        if len(canonical.encode("utf-8")) > self.settings.max_event_bytes:
            raise SentinelError(
                "EVENT_TOO_LARGE",
                "The canonical event exceeds the configured maximum size.",
                status_code=413,
                details={
                    "max_event_bytes": self.settings.max_event_bytes,
                    "actual_bytes": len(canonical.encode("utf-8")),
                },
            )

        self._validate_sequence_bounds(event)
        content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        now = self.clock()

        try:
            return self._ingest_once(
                event,
                canonical=canonical,
                content_hash=content_hash,
                now=now,
            )
        except SentinelError as exc:
            if exc.code in _CONFLICT_CODES:
                self._record_conflict(event, canonical, exc, now)
            raise
        except IntegrityError:
            # A concurrent writer won the unique-constraint race. Re-read and
            # resolve once; the second attempt is normally a duplicate.
            try:
                return self._ingest_once(
                    event,
                    canonical=canonical,
                    content_hash=content_hash,
                    now=now,
                )
            except SentinelError as exc:
                if exc.code in _CONFLICT_CODES:
                    self._record_conflict(event, canonical, exc, now)
                raise
            except IntegrityError as exc:
                conflict = SentinelError(
                    "CONCURRENT_INGEST_CONFLICT",
                    "Concurrent ingestion could not be resolved deterministically.",
                    status_code=409,
                    details={
                        "conversation_id": str(event.conversation_id),
                        "event_id": str(event.event_id),
                        "sequence": event.sequence,
                    },
                )
                self._record_conflict(event, canonical, conflict, now)
                raise conflict from exc

    def _ingest_once(
        self,
        event: Event,
        *,
        canonical: str,
        content_hash: str,
        now: datetime,
    ) -> IngestResult:
        conversation_id = str(event.conversation_id)

        with self.database.write() as conn:
            existing = repo.get_event_by_event_id(
                conn,
                conversation_id=conversation_id,
                event_id=str(event.event_id),
            )
            if existing is not None:
                if existing["content_hash"] == content_hash:
                    return IngestResult(
                        event_id=event.event_id,
                        conversation_id=event.conversation_id,
                        sequence=existing["sequence"],
                        received_at=ensure_utc(existing["received_at"]),
                        duplicate=True,
                    )
                raise SentinelError(
                    "EVENT_ID_CONFLICT",
                    "The event_id already exists with different content.",
                    status_code=409,
                    details={
                        "conversation_id": conversation_id,
                        "event_id": str(event.event_id),
                    },
                )

            sequence_row = repo.get_event_by_sequence(
                conn,
                conversation_id=conversation_id,
                sequence=event.sequence,
            )
            if sequence_row is not None:
                raise SentinelError(
                    "SEQUENCE_CONFLICT",
                    "The sequence already exists with a different event_id.",
                    status_code=409,
                    details={
                        "conversation_id": conversation_id,
                        "sequence": event.sequence,
                        "existing_event_id": sequence_row["event_id"],
                        "incoming_event_id": str(event.event_id),
                    },
                )

            conversation = repo.get_conversation(conn, conversation_id)
            incoming_chars = (
                len(event.payload.text) if isinstance(event.payload, TurnPayload) else 0
            )
            current_chars = conversation["transcript_chars"] if conversation else 0
            if current_chars + incoming_chars > self.settings.max_transcript_chars:
                raise SentinelError(
                    "TRANSCRIPT_TOO_LARGE",
                    "The conversation transcript exceeds the configured maximum size.",
                    status_code=413,
                    details={
                        "conversation_id": conversation_id,
                        "max_transcript_chars": self.settings.max_transcript_chars,
                        "current_chars": current_chars,
                        "incoming_chars": incoming_chars,
                    },
                )

            if conversation is None:
                repo.insert_conversation(
                    conn,
                    event=event,
                    now=now,
                    received_at=now,
                )
            else:
                repo.update_conversation_on_event(
                    conn,
                    conversation=conversation,
                    event=event,
                    now=now,
                    received_at=now,
                )

            repo.insert_event(
                conn,
                event=event,
                event_json=canonical,
                content_hash=content_hash,
                received_at=now,
            )
            repo.upsert_verification_job(
                conn,
                conversation_id=conversation_id,
                now=now,
            )

        return IngestResult(
            event_id=event.event_id,
            conversation_id=event.conversation_id,
            sequence=event.sequence,
            received_at=now,
            duplicate=False,
        )

    def _validate_sequence_bounds(self, event: Event) -> None:
        max_sequence = self.settings.max_events_per_conversation
        if event.sequence > max_sequence:
            raise SentinelError(
                "SEQUENCE_OUT_OF_RANGE",
                "The event sequence exceeds the configured conversation limit.",
                status_code=422,
                details={
                    "conversation_id": str(event.conversation_id),
                    "sequence": event.sequence,
                    "max_sequence": max_sequence,
                },
            )
        if isinstance(event.payload, ConversationEndedPayload):
            if event.payload.final_sequence > max_sequence:
                raise SentinelError(
                    "SEQUENCE_OUT_OF_RANGE",
                    "The final_sequence exceeds the configured conversation limit.",
                    status_code=422,
                    details={
                        "conversation_id": str(event.conversation_id),
                        "final_sequence": event.payload.final_sequence,
                        "max_sequence": max_sequence,
                    },
                )

    def _record_conflict(
        self,
        event: Event,
        canonical: str,
        error: SentinelError,
        now: datetime,
    ) -> None:
        try:
            with self.database.write() as conn:
                repo.record_conflict(
                    conn,
                    conversation_id=str(event.conversation_id),
                    event_id=str(event.event_id),
                    sequence=event.sequence,
                    reason=error.code,
                    attempted_json=canonical,
                    received_at=now,
                )
        except Exception:
            # Conflict logging must not hide the original ingestion error.
            logger.exception("failed to record ingestion conflict")
