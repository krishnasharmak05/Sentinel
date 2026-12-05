"""Database bootstrap and transaction helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import StaticPool

from .migrations import apply_migrations


class Database:
    """Thin SQLAlchemy Core wrapper.

    SQLite uses ``isolation_level=None`` plus an explicit ``BEGIN IMMEDIATE`` for
    write transactions. This makes write intent explicit and avoids deferred
    transaction upgrade problems during concurrent ingestion. Reads are
    autocommit; SQLite WAL mode lets them proceed alongside a writer.
    """

    def __init__(self, url: str, *, sqlite_busy_timeout_ms: int = 30_000) -> None:
        self.url = url
        self._sqlite = url.startswith("sqlite")
        self._sqlite_busy_timeout_ms = sqlite_busy_timeout_ms

        connect_args: dict[str, Any] = {}
        engine_kwargs: dict[str, Any] = {}
        if self._sqlite:
            connect_args = {
                "check_same_thread": False,
                "timeout": sqlite_busy_timeout_ms / 1_000,
                "isolation_level": None,
            }
            if ":memory:" in url:
                engine_kwargs["poolclass"] = StaticPool

        self.engine: Engine = create_engine(
            url,
            connect_args=connect_args,
            pool_pre_ping=True,
            **engine_kwargs,
        )

        if self._sqlite:
            event.listen(self.engine, "connect", self._configure_sqlite)

    def _configure_sqlite(self, dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute(f"PRAGMA busy_timeout={self._sqlite_busy_timeout_ms}")
        finally:
            cursor.close()

    def initialize(self) -> list[int]:
        with self.write() as conn:
            return apply_migrations(conn)

    @contextmanager
    def write(self) -> Iterator[Connection]:
        if self._sqlite:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                try:
                    yield conn
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
        else:
            with self.engine.begin() as conn:
                yield conn

    @contextmanager
    def read(self) -> Iterator[Connection]:
        with self.engine.connect() as conn:
            yield conn

    def ping(self) -> None:
        with self.read() as conn:
            conn.execute(text("SELECT 1"))

    def dispose(self) -> None:
        self.engine.dispose()
