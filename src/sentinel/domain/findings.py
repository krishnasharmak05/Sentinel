"""Findings and evidence references.

A finding is the only unit that can influence a decision. Every finding must
carry at least one evidence reference, and that reference must resolve to an
event in the same conversation. The finding ID is deterministic so replay and
repeated verification cannot create duplicate findings for the same rule
occurrence.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_ORDER: dict[Severity, int] = {
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}


def max_severity(severities: list[Severity]) -> Severity | None:
    if not severities:
        return None
    return max(severities, key=lambda item: SEVERITY_ORDER[item])


class DetectorKind(StrEnum):
    DETERMINISTIC = "deterministic"
    INVARIANT = "invariant"
    SEMANTIC = "semantic"


class FindingStatus(StrEnum):
    CONFIRMED = "confirmed"
    POTENTIAL = "potential"


class EvidenceKind(StrEnum):
    QUOTE = "quote"
    STRUCTURED = "structured"
    STATE_FACT = "state_fact"


class DetectorRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DetectorKind
    ref: str = Field(min_length=1, max_length=512)
    version: str = Field(default="1", min_length=1, max_length=32)
    method: str | None = Field(default=None, max_length=128)


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: EvidenceKind
    event_id: UUID
    quote: str | None = Field(default=None, max_length=20_000)
    field: str | None = Field(default=None, max_length=128)
    value: str | None = Field(default=None, max_length=2_000)
    source_event_ids: list[UUID] = Field(default_factory=list)


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy_id: str | None = Field(default=None, max_length=64)
    policy_version: str | None = Field(default=None, max_length=32)
    invariant_id: str | None = Field(default=None, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    severity: Severity
    status: FindingStatus
    confidence: float | None = Field(default=None, ge=0, le=1)
    title: str = Field(min_length=1, max_length=256)
    explanation: str = Field(min_length=1, max_length=4_000)
    evidence: list[EvidenceRef] = Field(min_length=1)
    detector: DetectorRef

    @model_validator(mode="after")
    def _exactly_one_source(self) -> Finding:
        has_policy = self.policy_id is not None
        has_invariant = self.invariant_id is not None
        if has_policy == has_invariant:
            raise ValueError("a finding must reference exactly one policy or invariant")
        if has_policy and self.policy_version is None:
            raise ValueError("a policy finding must record the policy version")
        if self.status is FindingStatus.CONFIRMED and self.confidence is not None:
            raise ValueError("deterministic confirmed findings do not carry a confidence value")
        return self


def deterministic_finding_id(
    *,
    policy_id: str,
    policy_version: str,
    conversation_id: UUID,
    rule_key: str,
    evidence_event_ids: list[UUID],
) -> str:
    """Stable finding identity across replay and repeated verification."""

    payload = {
        "policy_id": policy_id,
        "policy_version": policy_version,
        "conversation_id": str(conversation_id),
        "rule_key": rule_key,
        "evidence_event_ids": sorted(str(event_id) for event_id in evidence_event_ids),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def invariant_finding_id(
    *,
    invariant_id: str,
    conversation_id: UUID,
    rule_key: str,
    evidence_event_ids: list[UUID],
) -> str:
    """Stable finding identity for a registered state invariant."""

    payload = {
        "invariant_id": invariant_id,
        "conversation_id": str(conversation_id),
        "rule_key": rule_key,
        "evidence_event_ids": sorted(str(event_id) for event_id in evidence_event_ids),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
