"""Policy catalog routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from sentinel.api.deps import require_api_key
from sentinel.domain.errors import SentinelError
from sentinel.domain.policies import PolicyDefinition

router = APIRouter(
    prefix="/v1/policies",
    tags=["policies"],
    dependencies=[Depends(require_api_key)],
)


@router.get(
    "",
    response_model=list[PolicyDefinition],
    summary="List the pinned policy catalog",
)
def list_policies(request: Request) -> list[PolicyDefinition]:
    bundle = request.app.state.policy_bundle
    return [policy.definition for policy in bundle.policies]


@router.get(
    "/{policy_id}/versions",
    response_model=list[PolicyDefinition],
    summary="List versions of one policy in the loaded bundle",
)
def policy_versions(policy_id: str, request: Request) -> list[PolicyDefinition]:
    bundle = request.app.state.policy_bundle
    versions = [
        policy.definition
        for policy in bundle.policies
        if policy.definition.id == policy_id
    ]
    if not versions:
        raise SentinelError(
            "POLICY_NOT_FOUND",
            "The policy is not present in the loaded bundle.",
            status_code=404,
            details={"policy_id": policy_id},
        )
    return versions
