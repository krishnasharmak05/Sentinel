"""SQLAlchemy Core schema.

Events, policy snapshots, verification runs, decisions, findings, and evidence
are append-only. Conversation and verification-job rows are operational
projections and may change.
"""

from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()

schema_migrations = Table(
    "schema_migrations",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("applied_at", DateTime(timezone=True), nullable=False),
)

conversations = Table(
    "conversations",
    metadata,
    Column("conversation_id", String(36), primary_key=True),
    Column("lifecycle", String(16), nullable=False),
    Column("event_count", Integer, nullable=False),
    Column("last_sequence", Integer, nullable=True),
    Column("final_sequence", Integer, nullable=True),
    Column("close_reason", String(32), nullable=True),
    Column("closed_at", DateTime(timezone=True), nullable=True),
    Column("post_close_count", Integer, nullable=False),
    Column("transcript_chars", Integer, nullable=False),
    Column("first_occurred_at", DateTime(timezone=True), nullable=True),
    Column("last_occurred_at", DateTime(timezone=True), nullable=True),
    Column("pinned_bundle_hash", String(64), nullable=True),
    Column("pinned_bundle_id", String(128), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

events = Table(
    "events",
    metadata,
    Column("global_seq", Integer, primary_key=True, autoincrement=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.conversation_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("event_id", String(36), nullable=False),
    Column("sequence", Integer, nullable=False),
    Column("type", String(64), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("actor_role", String(16), nullable=False),
    Column("actor_id", String(128), nullable=True),
    Column("event_json", Text, nullable=False),
    Column("content_hash", String(64), nullable=False),
    UniqueConstraint(
        "conversation_id",
        "event_id",
        name="uq_events_conversation_event",
    ),
    UniqueConstraint(
        "conversation_id",
        "sequence",
        name="uq_events_conversation_sequence",
    ),
    Index("ix_events_conversation_sequence", "conversation_id", "sequence"),
)

ingest_conflicts = Table(
    "ingest_conflicts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String(36), nullable=False),
    Column("event_id", String(36), nullable=True),
    Column("sequence", Integer, nullable=True),
    Column("reason", String(64), nullable=False),
    Column("attempted_json", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
)

verification_jobs = Table(
    "verification_jobs",
    metadata,
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("status", String(16), nullable=False),
    Column("requested_version", Integer, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("last_error", Text, nullable=True),
    Column("lease_owner", String(128), nullable=True),
    Column("lease_until", DateTime(timezone=True), nullable=True),
    Column("requested_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

policy_bundles = Table(
    "policy_bundles",
    metadata,
    Column("bundle_hash", String(64), primary_key=True),
    Column("bundle_id", String(128), nullable=False),
    Column("schema_version", String(16), nullable=False),
    Column("bundle_json", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

policy_versions = Table(
    "policy_versions",
    metadata,
    Column("policy_id", String(64), primary_key=True),
    Column("version", String(32), primary_key=True),
    Column("policy_hash", String(64), nullable=False),
    Column("definition_json", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

verification_runs = Table(
    "verification_runs",
    metadata,
    Column("run_id", String(36), primary_key=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.conversation_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("trigger", String(32), nullable=False),
    Column("status", String(16), nullable=False),
    Column("input_hash", String(64), nullable=False),
    Column("bundle_hash", String(64), nullable=False),
    Column("config_hash", String(64), nullable=False),
    Column("event_watermark", Integer, nullable=True),
    Column("event_count", Integer, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("completed_at", DateTime(timezone=True), nullable=False),
    Column("error", Text, nullable=True),
    Index("ix_verification_runs_conversation", "conversation_id", "started_at"),
)

semantic_calls = Table(
    "semantic_calls",
    metadata,
    Column("call_id", String(36), primary_key=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.conversation_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("input_hash", String(64), nullable=False),
    Column("provider", String(128), nullable=False),
    Column("model", String(256), nullable=False),
    Column("prompt_version", String(64), nullable=False),
    Column("redaction_version", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("latency_ms", Float, nullable=False),
    Column("response_hash", String(64), nullable=True),
    Column("error", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_semantic_calls_conversation", "conversation_id", "created_at"),
)

decisions = Table(
    "decisions",
    metadata,
    Column("decision_id", String(64), primary_key=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.conversation_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("revision", Integer, nullable=False),
    Column("decision", String(16), nullable=False),
    Column("max_severity", String(16), nullable=True),
    Column("status", String(16), nullable=False),
    Column("provisional_reason", String(32), nullable=True),
    Column("reason_codes_json", Text, nullable=False),
    Column("summary", Text, nullable=False),
    Column("input_hash", String(64), nullable=False),
    Column("bundle_hash", String(64), nullable=False),
    Column("config_hash", String(64), nullable=False),
    Column("coverage_json", Text, nullable=False),
    Column("event_watermark", Integer, nullable=True),
    Column("trigger", String(32), nullable=False),
    Column("finding_count", Integer, nullable=False),
    Column(
        "supersedes_decision_id",
        String(64),
        ForeignKey("decisions.decision_id", ondelete="RESTRICT"),
        nullable=True,
    ),
    Column(
        "run_id",
        String(36),
        ForeignKey("verification_runs.run_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "conversation_id",
        "revision",
        name="uq_decisions_conversation_revision",
    ),
    Index("ix_decisions_conversation", "conversation_id", "revision"),
)

findings = Table(
    "findings",
    metadata,
    Column(
        "decision_id",
        String(64),
        ForeignKey("decisions.decision_id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column("finding_id", String(64), primary_key=True),
    Column("policy_id", String(64), nullable=True),
    Column("policy_version", String(32), nullable=True),
    Column("invariant_id", String(64), nullable=True),
    Column("category", String(64), nullable=False),
    Column("severity", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("confidence", Float, nullable=True),
    Column("title", String(256), nullable=False),
    Column("explanation", Text, nullable=False),
    Column("detector_kind", String(16), nullable=False),
    Column("detector_ref", String(512), nullable=False),
    Column("detector_version", String(32), nullable=False),
    Column("detector_method", String(128), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_findings_policy", "policy_id", "policy_version"),
)

finding_evidence = Table(
    "finding_evidence",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("decision_id", String(64), nullable=False),
    Column("finding_id", String(64), nullable=False),
    Column("evidence_index", Integer, nullable=False),
    Column("kind", String(16), nullable=False),
    Column("event_id", String(36), nullable=False),
    Column("quote", Text, nullable=True),
    Column("field", String(128), nullable=True),
    Column("value", Text, nullable=True),
    Column("source_event_ids_json", Text, nullable=False),
    ForeignKeyConstraint(
        ["decision_id", "finding_id"],
        ["findings.decision_id", "findings.finding_id"],
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "decision_id",
        "finding_id",
        "evidence_index",
        name="uq_finding_evidence_index",
    ),
    Index("ix_finding_evidence_event", "event_id"),
)
