"""Conversation read routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from sentinel.api.deps import require_api_key
from sentinel.domain.decisions import DecisionRecord, Trigger
from sentinel.domain.views import ConversationView, EventRecord

router = APIRouter(
    prefix="/v1",
    tags=["conversations"],
    dependencies=[Depends(require_api_key)],
)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationView,
    summary="Read conversation metadata and ordering status",
)
def get_conversation(
    conversation_id: UUID,
    request: Request,
) -> ConversationView:
    return request.app.state.conversations.get(conversation_id)


@router.get(
    "/conversations/{conversation_id}/events",
    response_model=list[EventRecord],
    summary="Read events in sequence order",
)
def list_events(
    conversation_id: UUID,
    request: Request,
    limit: int = Query(default=100, ge=1, le=1_000),
    offset: int = Query(default=0, ge=0),
) -> list[EventRecord]:
    return request.app.state.conversations.events(
        conversation_id,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/conversations/{conversation_id}/verify",
    response_model=DecisionRecord,
    summary="Run an explicit verification pass",
)
def verify_conversation(
    conversation_id: UUID,
    request: Request,
) -> DecisionRecord:
    return request.app.state.verification.verify(
        conversation_id,
        trigger=Trigger.EXPLICIT,
    ).decision
