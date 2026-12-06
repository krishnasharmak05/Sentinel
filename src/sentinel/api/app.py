"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinel import __version__
from sentinel.api.errors import register_error_handlers
from sentinel.api.routes import conversations as conversation_routes
from sentinel.api.routes import decisions as decision_routes
from sentinel.api.routes import events as event_routes
from sentinel.api.routes import metrics as metrics_routes
from sentinel.api.routes import operations
from sentinel.api.routes import policies as policy_routes
from sentinel.ingestion.service import IngestionService
from sentinel.persistence.db import Database
from sentinel.policies.bundle import load_bundle
from sentinel.services.conversations import ConversationService
from sentinel.services.decisions import DecisionService
from sentinel.services.mlflow_tracking import MlflowSemanticCallTracker
from sentinel.services.semantic import (
    MockSemanticAnalyzer,
    OpenAICompatibleSemanticAnalyzer,
    SemanticAnalyzer,
)
from sentinel.services.verification import VerificationService
from sentinel.settings import Settings
from sentinel.workers.outbox import VerificationOutboxWorker

logger = logging.getLogger(__name__)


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
    semantic_analyzer = _build_semantic_analyzer(resolved)
    verification = VerificationService(
        database,
        resolved,
        bundle,
        semantic_analyzer=semantic_analyzer,
    )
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
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[resolved.dashboard_origin],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["X-API-Key", "Content-Type"],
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
    app.include_router(metrics_routes.router)
    app.include_router(metrics_routes.protected_router)

    return app


def _build_semantic_analyzer(settings: Settings) -> SemanticAnalyzer | None:
    if not settings.semantic_enabled:
        return None
    if settings.llm_model == "offline-mock":
        return MockSemanticAnalyzer(
            model=settings.llm_model,
            prompt_version=settings.llm_prompt_version,
        )
    if settings.llm_api_key is None:
        return None
    return OpenAICompatibleSemanticAnalyzer(
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
        max_tokens=settings.llm_max_tokens,
        prompt_version=settings.llm_prompt_version,
        redaction_version=settings.llm_redaction_version,
        tracker=_build_mlflow_tracker(settings),
    )


def _build_mlflow_tracker(settings: Settings):
    if not settings.mlflow_enabled:
        return None
    try:
        return MlflowSemanticCallTracker(
            tracking_uri=settings.mlflow_tracking_uri,
            experiment=settings.mlflow_experiment,
        )
    except Exception:  # noqa: BLE001 - optional telemetry must not block startup
        logger.exception("MLflow is enabled but unavailable; continuing without telemetry")
        return None


def _resolve_bundle_path(raw: str) -> Path:
    """Resolve the bundle relative to the working directory or the repo root."""

    path = Path(raw)
    if path.is_absolute() or path.is_file():
        return path
    repo_candidate = Path(__file__).resolve().parents[3] / path
    return repo_candidate if repo_candidate.is_file() else path
