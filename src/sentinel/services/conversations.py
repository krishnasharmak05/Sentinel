"""Conversation query service.

Ordering gaps are computed from the event store rather than maintained as
mutable counters. This keeps the projection rebuildable and avoids silently
losing a gap during concurrent ingestion.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sentinel.domain.errors import SentinelError
from sentinel.domain.time import ensure_utc
from sentinel.domain.views import ConversationView, EventRecord
from sentinel.persistence import repositories as repo
from sentinel.persistence.db import Database


class ConversationService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, conversation_id: UUID) -> ConversationView:
        conversation_id_str = str(conversation_id)
        with self.database.read() as conn:
            conversation = repo.get_conversation(conn, conversation_id_str)
            if conversation is None:
                raise self._not_found(conversation_id_str)
            sequences = repo.list_sequences(conn, conversation_id=conversation_id_str)

        return self._build_view(conversation, sequences)

    def events(
        self,
        conversation_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> list[EventRecord]:
        conversation_id_str = str(conversation_id)
        with self.database.read() as conn:
            conversation = repo.get_conversation(conn, conversation_id_str)
            if conversation is None:
                raise self._not_found(conversation_id_str)
            rows = repo.list_events(
                conn,
                conversation_id=conversation_id_str,
                limit=limit,
                offset=offset,
            )

        return [self._to_record(row) for row in rows]

    def _build_view(
        self,
        conversation: Mapping[str, Any],
        sequences: list[int],
    ) -> ConversationView:
        sequence_set = set(sequences)
        closed = conversation["lifecycle"] == "CLOSED"
        final_sequence = conversation["final_sequence"]
        expected_max = (
            final_sequence
            if closed and final_sequence is not None
            else (conversation["last_sequence"] or 0)
        )

        missing = [
            sequence
            for sequence in range(1, expected_max + 1)
            if sequence not in sequence_set
        ]

        contiguous_through = 0
        while contiguous_through + 1 in sequence_set:
            contiguous_through += 1

        is_complete = (
            closed
            and final_sequence is not None
            and not missing
            and contiguous_through >= final_sequence
        )

        return ConversationView(
            conversation_id=conversation["conversation_id"],
            lifecycle=conversation["lifecycle"],
            event_count=len(sequences),
            last_sequence=conversation["last_sequence"],
            final_sequence=final_sequence,
            contiguous_through=contiguous_through,
            missing_sequences=missing,
            closed=closed,
            is_complete=is_complete,
            post_close_count=conversation["post_close_count"],
            transcript_chars=conversation["transcript_chars"],
            first_occurred_at=(
                ensure_utc(conversation["first_occurred_at"])
                if conversation["first_occurred_at"] is not None
                else None
            ),
            last_occurred_at=(
                ensure_utc(conversation["last_occurred_at"])
                if conversation["last_occurred_at"] is not None
                else None
            ),
            created_at=ensure_utc(conversation["created_at"]),
            updated_at=ensure_utc(conversation["updated_at"]),
        )

    @staticmethod
    def _to_record(row: Mapping[str, Any]) -> EventRecord:
        body = json.loads(row["event_json"])
        body["received_at"] = ensure_utc(row["received_at"])
        body["content_hash"] = row["content_hash"]
        return EventRecord.model_validate(body)

    @staticmethod
    def _not_found(conversation_id: str) -> SentinelError:
        return SentinelError(
            "CONVERSATION_NOT_FOUND",
            "The conversation does not exist.",
            status_code=404,
            details={"conversation_id": conversation_id},
        )
