"""Event ingestion routes."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError

from sentinel.api.deps import require_api_key
from sentinel.api.errors import safe_validation_errors
from sentinel.api.schemas import (
    BatchIngestRequest,
    BatchIngestResponse,
    BatchItemResult,
    ErrorBody,
    IngestReceipt,
)
from sentinel.domain.decisions import Trigger
from sentinel.domain.errors import SentinelError
from sentinel.domain.events import Event, EventType
from sentinel.ingestion.service import IngestResult

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1",
    tags=["events"],
    dependencies=[Depends(require_api_key)],
)


def _trigger_for(event: Event) -> Trigger:
    if event.type is EventType.CONVERSATION_ENDED:
        return Trigger.CONVERSATION_CLOSED
    return Trigger.ON_INGEST


def _verify_after_ingest(request: Request, event: Event) -> None:
    """Run verification without rejecting an already-persisted event.

    A failure here is recorded on the verification job inside the service. The
    event remains accepted because ingestion and analysis are deliberately
    separate failure domains.
    """

    if not request.app.state.settings.verification_on_ingest:
        return
    try:
        request.app.state.verification.verify(
            event.conversation_id,
            trigger=_trigger_for(event),
        )
    except Exception:
        logger.exception(
            "post-ingest verification failed for conversation %s",
            event.conversation_id,
        )


def _receipt(result: IngestResult) -> IngestReceipt:
    return IngestReceipt(
        event_id=result.event_id,
        conversation_id=result.conversation_id,
        sequence=result.sequence,
        received_at=result.received_at,
        duplicate=result.duplicate,
        status="duplicate" if result.duplicate else "accepted",
    )


@router.post(
    "/events",
    response_model=IngestReceipt,
    status_code=201,
    summary="Ingest one conversation event",
)
def ingest_event(
    event: Event,
    request: Request,
    response: Response,
) -> IngestReceipt:
    result = request.app.state.ingestion.ingest(event)
    if not result.duplicate:
        _verify_after_ingest(request, event)
    response.status_code = 200 if result.duplicate else 201
    return _receipt(result)


@router.post(
    "/events:batch",
    response_model=BatchIngestResponse,
    summary="Ingest a bounded batch of events, item by item",
)
def ingest_batch(
    payload: BatchIngestRequest,
    request: Request,
) -> BatchIngestResponse:
    settings = request.app.state.settings
    if len(payload.events) > settings.max_batch_size:
        raise SentinelError(
            "BATCH_TOO_LARGE",
            "The batch exceeds the configured maximum size.",
            status_code=413,
            details={
                "max_batch_size": settings.max_batch_size,
                "actual_size": len(payload.events),
            },
        )

    service = request.app.state.ingestion
    results: list[BatchItemResult] = []
    accepted = 0
    duplicates = 0
    rejected = 0
    verify_pending: dict[str, Event] = {}

    for index, item in enumerate(payload.events):
        try:
            event = Event.model_validate(item)
        except ValidationError as exc:
            rejected += 1
            results.append(
                BatchItemResult(
                    index=index,
                    status="rejected",
                    error=ErrorBody(
                        code="VALIDATION_ERROR",
                        message="The event is invalid.",
                        details={"errors": safe_validation_errors(exc)},
                    ),
                )
            )
            continue

        try:
            result = service.ingest(event)
        except SentinelError as exc:
            rejected += 1
            results.append(
                BatchItemResult(
                    index=index,
                    status="rejected",
                    event_id=event.event_id,
                    conversation_id=event.conversation_id,
                    sequence=event.sequence,
                    error=ErrorBody(
                        code=exc.code,
                        message=exc.message,
                        details=exc.details,
                    ),
                )
            )
            continue

        status: Literal["accepted", "duplicate"] = (
            "duplicate" if result.duplicate else "accepted"
        )
        if result.duplicate:
            duplicates += 1
        else:
            accepted += 1
            key = str(result.conversation_id)
            previous = verify_pending.get(key)
            if previous is None or event.type is EventType.CONVERSATION_ENDED:
                verify_pending[key] = event

        results.append(
            BatchItemResult(
                index=index,
                status=status,
                event_id=result.event_id,
                conversation_id=result.conversation_id,
                sequence=result.sequence,
                receipt=_receipt(result),
            )
        )

    if request.app.state.settings.verification_on_ingest:
        for event in verify_pending.values():
            _verify_after_ingest(request, event)

    return BatchIngestResponse(
        results=results,
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
    )
