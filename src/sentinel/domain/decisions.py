"""Decision records, coverage, and deterministic decision identity."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .findings import Finding, Severity
from .policies import PolicyOutcomeStatus


class Decision(StrEnum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    CRITICAL = "CRITICAL"


class DecisionStatus(StrEnum):
    FINAL = "final"
    PROVISIONAL = "provisional"


class ProvisionalReason(StrEnum):
    CONVERSATION_ACTIVE = "conversation_active"
    IDLE_TIMEOUT = "idle_timeout"
    VERIFICATION_ERROR = "verification_error"


class Trigger(StrEnum):
    ON_INGEST = "on_ingest"
    CONVERSATION_CLOSED = "conversation_closed"
    EXPLICIT = "explicit"
    IDLE_TIMEOUT = "idle_timeout"


class ReasonCode(StrEnum):
    CONVERSATION_ACTIVE = "CONVERSATION_ACTIVE"
    IDLE_TIMEOUT = "IDLE_TIMEOUT"
    INCOMPLETE_STREAM = "INCOMPLETE_STREAM"
    POST_CLOSE_EVENTS = "POST_CLOSE_EVENTS"
    POLICY_ERROR = "POLICY_ERROR"
    ANALYZER_SKIPPED = "ANALYZER_SKIPPED"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED_LANGUAGE"
    FINDINGS_PRESENT = "FINDINGS_PRESENT"
    CRITICAL_OR_HIGH_FINDING = "CRITICAL_OR_HIGH_FINDING"
    STATE_ANOMALY = "STATE_ANOMALY"
    NO_FINDINGS = "NO_FINDINGS"
    VERIFICATION_ERROR = "VERIFICATION_ERROR"
    PROVISIONAL_DECISION = "PROVISIONAL_DECISION"


class PolicyCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str
    policy_version: str
    status: PolicyOutcomeStatus
    finding_count: int = Field(ge=0)
    error: str | None = None


class AnalyzerCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required: int = Field(ge=0)
    completed: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)
    policies: list[PolicyCoverage] = Field(default_factory=list)
    unsupported_languages: list[str] = Field(default_factory=list)
    language_assumed: bool = False
    post_close_event_count: int = Field(default=0, ge=0)


class DecisionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    conversation_id: UUID
    revision: int = Field(ge=1)
    decision: Decision
    max_severity: Severity | None = None
    status: DecisionStatus
    provisional_reason: ProvisionalReason | None = None
    reason_codes: list[str] = Field(default_factory=list)
    summary: str
    input_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    bundle_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    config_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    event_watermark: int | None = None
    trigger: Trigger
    supersedes_decision_id: str | None = None
    created_at: datetime
    findings: list[Finding] = Field(default_factory=list)
    coverage: AnalyzerCoverage


class DecisionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: str
    conversation_id: UUID
    revision: int
    decision: Decision
    max_severity: Severity | None = None
    status: DecisionStatus
    provisional_reason: ProvisionalReason | None = None
    reason_codes: list[str] = Field(default_factory=list)
    trigger: Trigger
    event_watermark: int | None = None
    bundle_hash: str
    finding_count: int = Field(ge=0)
    created_at: datetime


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_input_hash(entries: Iterable[tuple[int, UUID, str]]) -> str:
    """Hash of the exact ordered event set used for a decision."""

    ordered = sorted(entries, key=lambda item: item[0])
    payload = [
        [sequence, str(event_id), content_hash]
        for sequence, event_id, content_hash in ordered
    ]
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def compute_config_hash(config: Mapping[str, object]) -> str:
    return hashlib.sha256(_canonical_json(dict(config)).encode("utf-8")).hexdigest()


def compute_decision_key(
    *,
    conversation_id: UUID,
    input_hash: str,
    bundle_hash: str,
    config_hash: str,
    trigger: Trigger,
) -> str:
    """Deterministic decision identity.

    The trigger is part of the key so an explicit re-audit or an idle-timeout
    sweep of the same event set is a distinct, auditable revision rather than a
    silent no-op. Repeating the same trigger over the same input returns the
    existing decision.
    """

    payload = {
        "conversation_id": str(conversation_id),
        "input_hash": input_hash,
        "bundle_hash": bundle_hash,
        "config_hash": config_hash,
        "trigger": trigger.value,
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def summary_from_record(record: DecisionRecord) -> DecisionSummary:
    return DecisionSummary(
        decision_id=record.decision_id,
        conversation_id=record.conversation_id,
        revision=record.revision,
        decision=record.decision,
        max_severity=record.max_severity,
        status=record.status,
        provisional_reason=record.provisional_reason,
        reason_codes=record.reason_codes,
        trigger=record.trigger,
        event_watermark=record.event_watermark,
        bundle_hash=record.bundle_hash,
        finding_count=len(record.findings),
        created_at=record.created_at,
    )
