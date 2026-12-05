"""Repository functions over SQLAlchemy Core connections.

These functions contain no policy logic. They persist events, maintain the
conversation ordering projection, and enqueue coalesced verification work.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import case, desc, insert, select, update
from sqlalchemy.engine import Connection

from sentinel.domain.errors import SentinelError
from sentinel.domain.events import (
    ConversationEndedPayload,
    Event,
    EventType,
    TurnPayload,
)

from .schema import (
    conversations,
    decisions,
    events,
    finding_evidence,
    findings,
    ingest_conflicts,
    policy_bundles,
    policy_versions,
    semantic_calls,
    verification_jobs,
    verification_runs,
)


def get_conversation(
    conn: Connection,
    conversation_id: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(conversations).where(
                conversations.c.conversation_id == conversation_id
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def insert_conversation(
    conn: Connection,
    *,
    event: Event,
    now: datetime,
    received_at: datetime,
) -> None:
    payload = event.payload
    ended = payload if isinstance(payload, ConversationEndedPayload) else None
    conn.execute(
        insert(conversations).values(
            conversation_id=str(event.conversation_id),
            lifecycle="CLOSED" if ended is not None else "ACTIVE",
            event_count=1,
            last_sequence=event.sequence,
            final_sequence=ended.final_sequence if ended is not None else None,
            close_reason=ended.reason if ended is not None else None,
            closed_at=received_at if ended is not None else None,
            post_close_count=0,
            transcript_chars=len(payload.text) if isinstance(payload, TurnPayload) else 0,
            first_occurred_at=event.occurred_at,
            last_occurred_at=event.occurred_at,
            created_at=now,
            updated_at=now,
        )
    )


def update_conversation_on_event(
    conn: Connection,
    *,
    conversation: Mapping[str, Any],
    event: Event,
    now: datetime,
    received_at: datetime,
) -> None:
    payload = event.payload
    closed_before = conversation["lifecycle"] == "CLOSED"

    values: dict[str, Any] = {
        "event_count": conversations.c.event_count + 1,
        "last_sequence": case(
            (
                conversations.c.last_sequence < event.sequence,
                event.sequence,
            ),
            else_=conversations.c.last_sequence,
        ),
        "first_occurred_at": case(
            (
                conversations.c.first_occurred_at.is_(None),
                event.occurred_at,
            ),
            (
                event.occurred_at < conversations.c.first_occurred_at,
                event.occurred_at,
            ),
            else_=conversations.c.first_occurred_at,
        ),
        "last_occurred_at": case(
            (
                conversations.c.last_occurred_at.is_(None),
                event.occurred_at,
            ),
            (
                event.occurred_at > conversations.c.last_occurred_at,
                event.occurred_at,
            ),
            else_=conversations.c.last_occurred_at,
        ),
        "updated_at": now,
    }

    if isinstance(payload, TurnPayload):
        values["transcript_chars"] = conversations.c.transcript_chars + len(payload.text)

    if closed_before:
        values["post_close_count"] = conversations.c.post_close_count + 1

    if isinstance(payload, ConversationEndedPayload):
        values.update(
            lifecycle="CLOSED",
            final_sequence=payload.final_sequence,
            close_reason=payload.reason,
            closed_at=received_at,
        )
    elif event.type is EventType.CONVERSATION_STARTED and not closed_before:
        values["lifecycle"] = "ACTIVE"

    conn.execute(
        update(conversations)
        .where(conversations.c.conversation_id == str(event.conversation_id))
        .values(**values)
    )


def get_event_by_event_id(
    conn: Connection,
    *,
    conversation_id: str,
    event_id: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(events).where(
                events.c.conversation_id == conversation_id,
                events.c.event_id == event_id,
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_event_by_sequence(
    conn: Connection,
    *,
    conversation_id: str,
    sequence: int,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(events).where(
                events.c.conversation_id == conversation_id,
                events.c.sequence == sequence,
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def insert_event(
    conn: Connection,
    *,
    event: Event,
    event_json: str,
    content_hash: str,
    received_at: datetime,
) -> None:
    conn.execute(
        insert(events).values(
            conversation_id=str(event.conversation_id),
            event_id=str(event.event_id),
            sequence=event.sequence,
            type=event.type.value,
            occurred_at=event.occurred_at,
            received_at=received_at,
            actor_role=event.actor.role.value,
            actor_id=event.actor.actor_id,
            event_json=event_json,
            content_hash=content_hash,
        )
    )


def list_events(
    conn: Connection,
    *,
    conversation_id: str,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(events)
            .where(events.c.conversation_id == conversation_id)
            .order_by(events.c.sequence.asc())
            .limit(limit)
            .offset(offset)
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def list_sequences(conn: Connection, *, conversation_id: str) -> list[int]:
    rows = conn.execute(
        select(events.c.sequence)
        .where(events.c.conversation_id == conversation_id)
        .order_by(events.c.sequence.asc())
    )
    return [row[0] for row in rows]


def upsert_verification_job(
    conn: Connection,
    *,
    conversation_id: str,
    now: datetime,
) -> None:
    existing = conn.execute(
        select(verification_jobs.c.requested_version).where(
            verification_jobs.c.conversation_id == conversation_id
        )
    ).first()

    if existing is None:
        conn.execute(
            insert(verification_jobs).values(
                conversation_id=conversation_id,
                status="pending",
                requested_version=1,
                attempts=0,
                last_error=None,
                requested_at=now,
                updated_at=now,
            )
        )
        return

    conn.execute(
        update(verification_jobs)
        .where(verification_jobs.c.conversation_id == conversation_id)
        .values(
            status="pending",
            requested_version=verification_jobs.c.requested_version + 1,
            last_error=None,
            lease_owner=None,
            lease_until=None,
            requested_at=now,
            updated_at=now,
        )
    )


def claim_verification_job(
    conn: Connection,
    *,
    now: datetime,
    owner: str,
    lease_until: datetime,
    max_attempts: int,
) -> dict[str, Any] | None:
    """Claim one pending or stale outbox row inside the caller's write tx."""

    row = (
        conn.execute(
            select(verification_jobs)
            .where(
                verification_jobs.c.attempts < max_attempts,
                (
                    (verification_jobs.c.status == "pending")
                    | (
                        (verification_jobs.c.status == "running")
                        & (verification_jobs.c.lease_until <= now)
                    )
                ),
            )
            .order_by(
                verification_jobs.c.requested_at.asc(),
                verification_jobs.c.conversation_id.asc(),
            )
            .limit(1)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None

    conversation_id = str(row["conversation_id"])
    conn.execute(
        update(verification_jobs)
        .where(verification_jobs.c.conversation_id == conversation_id)
        .values(
            status="running",
            lease_owner=owner,
            lease_until=lease_until,
            updated_at=now,
        )
    )
    claimed = dict(row)
    claimed.update(
        status="running",
        lease_owner=owner,
        lease_until=lease_until,
        updated_at=now,
    )
    return claimed


def record_conflict(
    conn: Connection,
    *,
    conversation_id: str,
    event_id: str | None,
    sequence: int | None,
    reason: str,
    attempted_json: str,
    received_at: datetime,
) -> None:
    conn.execute(
        insert(ingest_conflicts).values(
            conversation_id=conversation_id,
            event_id=event_id,
            sequence=sequence,
            reason=reason,
            attempted_json=attempted_json,
            received_at=received_at,
        )
    )


def pin_bundle_if_needed(
    conn: Connection,
    *,
    conversation: Mapping[str, Any],
    bundle_hash: str,
    bundle_id: str,
    now: datetime,
) -> None:
    pinned_hash = conversation["pinned_bundle_hash"]
    if pinned_hash is None:
        conn.execute(
            update(conversations)
            .where(
                conversations.c.conversation_id == conversation["conversation_id"]
            )
            .values(
                pinned_bundle_hash=bundle_hash,
                pinned_bundle_id=bundle_id,
                updated_at=now,
            )
        )
        return
    if pinned_hash != bundle_hash:
        raise SentinelError(
            "BUNDLE_PIN_MISMATCH",
            "The conversation is pinned to a different policy bundle.",
            status_code=409,
            details={
                "conversation_id": conversation["conversation_id"],
                "pinned_bundle_hash": pinned_hash,
                "requested_bundle_hash": bundle_hash,
            },
        )


def get_policy_bundle(
    conn: Connection,
    bundle_hash: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(policy_bundles).where(
                policy_bundles.c.bundle_hash == bundle_hash
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def ensure_policy_bundle(
    conn: Connection,
    *,
    bundle_hash: str,
    bundle_id: str,
    schema_version: str,
    bundle_json: str,
    now: datetime,
) -> None:
    existing = get_policy_bundle(conn, bundle_hash)
    if existing is not None:
        if existing["bundle_json"] != bundle_json:
            raise SentinelError(
                "BUNDLE_HASH_COLLISION",
                "A stored policy bundle does not match its content hash.",
                status_code=500,
                details={"bundle_hash": bundle_hash},
            )
        return
    conn.execute(
        insert(policy_bundles).values(
            bundle_hash=bundle_hash,
            bundle_id=bundle_id,
            schema_version=schema_version,
            bundle_json=bundle_json,
            created_at=now,
        )
    )


def get_policy_version(
    conn: Connection,
    *,
    policy_id: str,
    version: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(policy_versions).where(
                policy_versions.c.policy_id == policy_id,
                policy_versions.c.version == version,
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def ensure_policy_version(
    conn: Connection,
    *,
    policy_id: str,
    version: str,
    policy_hash: str,
    definition_json: str,
    now: datetime,
) -> None:
    existing = get_policy_version(conn, policy_id=policy_id, version=version)
    if existing is not None:
        if existing["policy_hash"] != policy_hash:
            raise SentinelError(
                "POLICY_VERSION_COLLISION",
                "A stored policy version does not match its content hash.",
                status_code=500,
                details={"policy_id": policy_id, "version": version},
            )
        return
    conn.execute(
        insert(policy_versions).values(
            policy_id=policy_id,
            version=version,
            policy_hash=policy_hash,
            definition_json=definition_json,
            created_at=now,
        )
    )


def insert_verification_run(
    conn: Connection,
    *,
    run_id: str,
    conversation_id: str,
    trigger: str,
    status: str,
    input_hash: str,
    bundle_hash: str,
    config_hash: str,
    event_watermark: int | None,
    event_count: int,
    started_at: datetime,
    completed_at: datetime,
    error: str | None,
) -> None:
    conn.execute(
        insert(verification_runs).values(
            run_id=run_id,
            conversation_id=conversation_id,
            trigger=trigger,
            status=status,
            input_hash=input_hash,
            bundle_hash=bundle_hash,
            config_hash=config_hash,
            event_watermark=event_watermark,
            event_count=event_count,
            started_at=started_at,
            completed_at=completed_at,
            error=error,
        )
    )


def insert_semantic_call(conn: Connection, values: Mapping[str, Any]) -> None:
    conn.execute(insert(semantic_calls).values(**dict(values)))


def update_verification_job(
    conn: Connection,
    *,
    conversation_id: str,
    status: str,
    now: datetime,
    error: str | None = None,
) -> None:
    conn.execute(
        update(verification_jobs)
        .where(verification_jobs.c.conversation_id == conversation_id)
        .values(
            status=status,
            attempts=verification_jobs.c.attempts + 1,
            last_error=error,
            lease_owner=None,
            lease_until=None,
            updated_at=now,
        )
    )


def requeue_failed_verification_job(
    conn: Connection,
    *,
    conversation_id: str,
    now: datetime,
    max_attempts: int,
) -> bool:
    """Return a failed worker attempt to pending when retry budget remains."""

    result = conn.execute(
        update(verification_jobs)
        .where(
            verification_jobs.c.conversation_id == conversation_id,
            verification_jobs.c.status == "failed",
            verification_jobs.c.attempts < max_attempts,
        )
        .values(
            status="pending",
            last_error=None,
            updated_at=now,
        )
    )
    return result.rowcount == 1


def get_verification_job(
    conn: Connection,
    conversation_id: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(verification_jobs).where(
                verification_jobs.c.conversation_id == conversation_id
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_decision(
    conn: Connection,
    decision_id: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(decisions).where(decisions.c.decision_id == decision_id)
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_latest_decision(
    conn: Connection,
    conversation_id: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(decisions)
            .where(decisions.c.conversation_id == conversation_id)
            .order_by(desc(decisions.c.revision))
            .limit(1)
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_next_revision(conn: Connection, conversation_id: str) -> int:
    row = conn.execute(
        select(decisions.c.revision)
        .where(decisions.c.conversation_id == conversation_id)
        .order_by(desc(decisions.c.revision))
        .limit(1)
    ).first()
    return 1 if row is None else int(row[0]) + 1


def insert_decision(conn: Connection, values: Mapping[str, Any]) -> None:
    conn.execute(insert(decisions).values(**dict(values)))


def insert_finding(conn: Connection, values: Mapping[str, Any]) -> None:
    conn.execute(insert(findings).values(**dict(values)))


def insert_finding_evidence(conn: Connection, values: Mapping[str, Any]) -> None:
    conn.execute(insert(finding_evidence).values(**dict(values)))


def list_decision_rows(
    conn: Connection,
    *,
    conversation_id: str,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(decisions)
            .where(decisions.c.conversation_id == conversation_id)
            .order_by(desc(decisions.c.revision))
            .limit(limit)
            .offset(offset)
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def list_finding_rows(
    conn: Connection,
    decision_id: str,
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(findings)
            .where(findings.c.decision_id == decision_id)
            .order_by(findings.c.finding_id.asc())
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def list_evidence_rows(
    conn: Connection,
    decision_id: str,
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(finding_evidence)
            .where(finding_evidence.c.decision_id == decision_id)
            .order_by(
                finding_evidence.c.finding_id.asc(),
                finding_evidence.c.evidence_index.asc(),
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def list_idle_active_conversations(
    conn: Connection,
    *,
    cutoff: datetime,
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(conversations)
            .where(
                conversations.c.lifecycle == "ACTIVE",
                conversations.c.updated_at <= cutoff,
            )
            .order_by(conversations.c.updated_at.asc())
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]
