"""Decision read routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from sentinel.api.deps import require_api_key
from sentinel.domain.decisions import (
    DecisionRecord,
    DecisionSummary,
    summary_from_record,
)

router = APIRouter(
    prefix="/v1",
    tags=["decisions"],
    dependencies=[Depends(require_api_key)],
)


@router.get(
    "/conversations/{conversation_id}/decisions",
    response_model=list[DecisionSummary],
    summary="List decision revisions for a conversation",
)
def list_decisions(
    conversation_id: UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[DecisionSummary]:
    return request.app.state.decisions.list_for_conversation(
        conversation_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/conversations/{conversation_id}/decisions/latest",
    response_model=DecisionRecord,
    summary="Read the latest decision revision for a conversation",
)
def latest_decision(
    conversation_id: UUID,
    request: Request,
) -> DecisionRecord:
    return request.app.state.decisions.latest(conversation_id)


@router.get(
    "/decisions/{decision_id}",
    response_model=DecisionRecord,
    summary="Read a decision with findings and evidence",
)
def get_decision(decision_id: str, request: Request) -> DecisionRecord:
    return request.app.state.decisions.get(decision_id)


@router.post(
    "/verification/idle-sweep",
    response_model=list[DecisionSummary],
    summary="Verify conversations that passed the idle timeout",
)
def idle_sweep(request: Request) -> list[DecisionSummary]:
    results = request.app.state.verification.sweep_idle()
    return [summary_from_record(result.decision) for result in results]
