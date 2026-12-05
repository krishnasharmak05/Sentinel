"""Small versioned migration runner.

Migration 1 creates the initial schema from SQLAlchemy table metadata. Migration
2 adds the Phase 2 audit tables and columns for existing databases and installs
SQLite append-only triggers. Future migrations are ordered functions; the
applied version is recorded in ``schema_migrations`` so startup is idempotent.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection, insert, inspect, select

from .schema import metadata, schema_migrations

Migration = tuple[int, str, Callable[[Connection], None]]

_APPEND_ONLY_TABLES = (
    "events",
    "ingest_conflicts",
    "policy_bundles",
    "policy_versions",
    "verification_runs",
    "semantic_calls",
    "decisions",
    "findings",
    "finding_evidence",
)


def _migration_001_initial_schema(conn: Connection) -> None:
    metadata.create_all(conn, checkfirst=True)


def _migration_002_phase2_audit(conn: Connection) -> None:
    metadata.create_all(conn, checkfirst=True)

    columns = {
        column["name"] for column in inspect(conn).get_columns("conversations")
    }
    if "pinned_bundle_hash" not in columns:
        conn.exec_driver_sql(
            "ALTER TABLE conversations ADD COLUMN pinned_bundle_hash VARCHAR(64)"
        )
    if "pinned_bundle_id" not in columns:
        conn.exec_driver_sql(
            "ALTER TABLE conversations ADD COLUMN pinned_bundle_id VARCHAR(128)"
        )

    if conn.dialect.name == "sqlite":
        for table in _APPEND_ONLY_TABLES:
            conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_update "
                f"BEFORE UPDATE ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )
            conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete "
                f"BEFORE DELETE ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def _migration_003_outbox_leases(conn: Connection) -> None:
    columns = {
        column["name"]
        for column in inspect(conn).get_columns("verification_jobs")
    }
    if "lease_owner" not in columns:
        conn.exec_driver_sql(
            "ALTER TABLE verification_jobs ADD COLUMN lease_owner VARCHAR(128)"
        )
    if "lease_until" not in columns:
        conn.exec_driver_sql(
            "ALTER TABLE verification_jobs ADD COLUMN lease_until DATETIME"
        )


def _migration_004_semantic_calls(conn: Connection) -> None:
    metadata.create_all(conn, checkfirst=True)
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql(
            "CREATE TRIGGER IF NOT EXISTS semantic_calls_no_update "
            "BEFORE UPDATE ON semantic_calls "
            "BEGIN SELECT RAISE(ABORT, 'semantic_calls is append-only'); END"
        )
        conn.exec_driver_sql(
            "CREATE TRIGGER IF NOT EXISTS semantic_calls_no_delete "
            "BEFORE DELETE ON semantic_calls "
            "BEGIN SELECT RAISE(ABORT, 'semantic_calls is append-only'); END"
        )


MIGRATIONS: tuple[Migration, ...] = (
    (1, "initial schema", _migration_001_initial_schema),
    (2, "phase 2 audit tables, bundle pin, append-only triggers", _migration_002_phase2_audit),
    (3, "verification outbox leases", _migration_003_outbox_leases),
    (4, "semantic call audit records", _migration_004_semantic_calls),
)


def apply_migrations(conn: Connection) -> list[int]:
    """Apply all pending migrations and return the versions applied."""

    schema_migrations.create(conn, checkfirst=True)
    applied = {row[0] for row in conn.execute(select(schema_migrations.c.version))}
    newly_applied: list[int] = []

    for version, _name, migration in MIGRATIONS:
        if version in applied:
            continue
        migration(conn)
        conn.execute(
            insert(schema_migrations).values(
                version=version,
                applied_at=datetime.now(UTC),
            )
        )
        newly_applied.append(version)

    return newly_applied
