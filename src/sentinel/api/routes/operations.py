"""Health and readiness routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["operations"])


@router.get("/healthz", summary="Liveness")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness")
def readyz(request: Request) -> JSONResponse:
    try:
        request.app.state.db.ping()
    except Exception:
        logger.exception("database readiness check failed")
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "database": "error",
                "worker": "error",
            },
        )
    worker = request.app.state.verification_worker
    worker_status = (
        "running"
        if worker.running
        else ("disabled" if not worker.enabled else "stopped")
    )
    if worker.enabled and not worker.running:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "database": "ok",
                "worker": worker_status,
            },
        )
    return JSONResponse(
        status_code=200,
        content={
            "status": "ready",
            "database": "ok",
            "worker": worker_status,
        },
    )
