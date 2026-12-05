"""Durable in-process verification outbox worker."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sentinel.domain.decisions import Trigger
from sentinel.domain.time import utcnow
from sentinel.persistence import repositories as repo
from sentinel.persistence.db import Database
from sentinel.services.verification import VerificationService

logger = logging.getLogger(__name__)


class VerificationOutboxWorker:
    """Poll, lease, and execute coalesced verification jobs."""

    def __init__(
        self,
        database: Database,
        verification: VerificationService,
        *,
        poll_seconds: float,
        lease_seconds: int,
        max_attempts: int,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.database = database
        self.verification = verification
        self.poll_seconds = poll_seconds
        self.lease_seconds = lease_seconds
        self.max_attempts = max_attempts
        self.clock = clock
        self.owner = f"worker-{uuid4()}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_heartbeat: datetime | None = None
        self._running = False

    @property
    def enabled(self) -> bool:
        return self._thread is not None

    @property
    def running(self) -> bool:
        return self._running

    @property
    def last_heartbeat(self) -> datetime | None:
        return self._last_heartbeat

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="sentinel-verification-worker",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        self._thread = None
        self._running = False

    def run_once(self) -> bool:
        now = self.clock()
        self._last_heartbeat = now
        with self.database.write() as conn:
            job = repo.claim_verification_job(
                conn,
                now=now,
                owner=self.owner,
                lease_until=now + timedelta(seconds=self.lease_seconds),
                max_attempts=self.max_attempts,
            )
        if job is None:
            return False

        conversation_id = UUID(str(job["conversation_id"]))
        try:
            with self.database.read() as conn:
                conversation = repo.get_conversation(conn, str(conversation_id))
            trigger = (
                Trigger.CONVERSATION_CLOSED
                if conversation is not None and conversation["lifecycle"] == "CLOSED"
                else Trigger.ON_INGEST
            )
            self.verification.verify(conversation_id, trigger=trigger)
        except Exception:
            logger.exception("verification outbox job failed for %s", conversation_id)
            with self.database.write() as conn:
                repo.requeue_failed_verification_job(
                    conn,
                    conversation_id=str(conversation_id),
                    now=self.clock(),
                    max_attempts=self.max_attempts,
                )
        return True

    def _run(self) -> None:
        self._running = True
        try:
            while not self._stop.is_set():
                worked = self.run_once()
                if not worked:
                    self._stop.wait(self.poll_seconds)
        finally:
            self._running = False
