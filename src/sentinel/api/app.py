"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from sentinel import __version__
from sentinel.api.errors import register_error_handlers
from sentinel.api.routes import conversations as conversation_routes
from sentinel.api.routes import decisions as decision_routes
from sentinel.api.routes import events as event_routes
from sentinel.api.routes import operations
from sentinel.api.routes import policies as policy_routes
from sentinel.ingestion.service import IngestionService
from sentinel.persistence.db import Database
from sentinel.policies.bundle import load_bundle
from sentinel.services.conversations import ConversationService
from sentinel.services.decisions import DecisionService
from sentinel.services.verification import VerificationService
from sentinel.settings import Settings
from sentinel.workers.outbox import VerificationOutboxWorker


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        database.initialize()
        if resolved.verification_worker_enabled:
            worker.start()
        try:
            yield
        finally:
            worker.stop()
            database.dispose()

    database = Database(
        resolved.database_url,
        sqlite_busy_timeout_ms=resolved.sqlite_busy_timeout_ms,
    )
    ingestion = IngestionService(database, resolved)
    conversations = ConversationService(database)
    decisions = DecisionService(database)
    bundle = load_bundle(_resolve_bundle_path(resolved.policy_bundle_path))
    verification = VerificationService(database, resolved, bundle)
    worker = VerificationOutboxWorker(
        database,
        verification,
        poll_seconds=resolved.verification_worker_poll_seconds,
        lease_seconds=resolved.verification_worker_lease_seconds,
        max_attempts=resolved.verification_worker_max_attempts,
    )

    app = FastAPI(
        title=resolved.app_name,
        version=__version__,
        description=(
            "Independent safety auditing and invariant verification for "
            "autonomous voice agents."
        ),
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.db = database
    app.state.ingestion = ingestion
    app.state.conversations = conversations
    app.state.decisions = decisions
    app.state.policy_bundle = bundle
    app.state.verification = verification
    app.state.verification_worker = worker

    register_error_handlers(app)
    app.include_router(event_routes.router)
    app.include_router(conversation_routes.router)
    app.include_router(decision_routes.router)
    app.include_router(policy_routes.router)
    app.include_router(operations.router)

    return app


def _resolve_bundle_path(raw: str) -> Path:
    """Resolve the bundle relative to the working directory or the repo root."""

    path = Path(raw)
    if path.is_absolute() or path.is_file():
        return path
    repo_candidate = Path(__file__).resolve().parents[3] / path
    return repo_candidate if repo_candidate.is_file() else path
