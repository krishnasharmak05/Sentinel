"""Decision query service and row-to-record assembly."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy.engine import Connection

from sentinel.domain.decisions import (
    AnalyzerCoverage,
    Decision,
    DecisionRecord,
    DecisionStatus,
    DecisionSummary,
    ProvisionalReason,
    Trigger,
)
from sentinel.domain.errors import SentinelError
from sentinel.domain.findings import (
    DetectorKind,
    DetectorRef,
    EvidenceKind,
    EvidenceRef,
    Finding,
    FindingStatus,
    Severity,
)
from sentinel.domain.time import ensure_utc
from sentinel.persistence import repositories as repo
from sentinel.persistence.db import Database


def load_decision(conn: Connection, decision_id: str) -> DecisionRecord:
    row = repo.get_decision(conn, decision_id)
    if row is None:
        raise _decision_not_found(decision_id)

    evidence_by_finding: dict[str, list[EvidenceRef]] = defaultdict(list)
    for item in repo.list_evidence_rows(conn, decision_id):
        evidence_by_finding[item["finding_id"]].append(
            EvidenceRef(
                kind=EvidenceKind(item["kind"]),
                event_id=UUID(item["event_id"]),
                quote=item["quote"],
                field=item["field"],
                value=item["value"],
                source_event_ids=[
                    UUID(value)
                    for value in json.loads(item["source_event_ids_json"])
                ],
            )
        )

    findings: list[Finding] = []
    for item in repo.list_finding_rows(conn, decision_id):
        evidence = evidence_by_finding.get(item["finding_id"], [])
        if not evidence:
            raise SentinelError(
                "DECISION_DATA_INVALID",
                "A persisted finding has no evidence rows.",
                status_code=500,
                details={
                    "decision_id": decision_id,
                    "finding_id": item["finding_id"],
                },
            )
        findings.append(
            Finding(
                finding_id=item["finding_id"],
                policy_id=item["policy_id"],
                policy_version=item["policy_version"],
                invariant_id=item["invariant_id"],
                category=item["category"],
                severity=Severity(item["severity"]),
                status=FindingStatus(item["status"]),
                confidence=item["confidence"],
                title=item["title"],
                explanation=item["explanation"],
                evidence=evidence,
                detector=DetectorRef(
                    kind=DetectorKind(item["detector_kind"]),
                    ref=item["detector_ref"],
                    version=item["detector_version"],
                    method=item["detector_method"],
                ),
            )
        )

    return DecisionRecord(
        decision_id=row["decision_id"],
        conversation_id=UUID(row["conversation_id"]),
        revision=row["revision"],
        decision=Decision(row["decision"]),
        max_severity=(
            Severity(row["max_severity"]) if row["max_severity"] is not None else None
        ),
        status=DecisionStatus(row["status"]),
        provisional_reason=(
            ProvisionalReason(row["provisional_reason"])
            if row["provisional_reason"] is not None
            else None
        ),
        reason_codes=list(json.loads(row["reason_codes_json"])),
        summary=row["summary"],
        input_hash=row["input_hash"],
        bundle_hash=row["bundle_hash"],
        config_hash=row["config_hash"],
        event_watermark=row["event_watermark"],
        trigger=Trigger(row["trigger"]),
        supersedes_decision_id=row["supersedes_decision_id"],
        created_at=ensure_utc(row["created_at"]),
        findings=findings,
        coverage=AnalyzerCoverage.model_validate_json(row["coverage_json"]),
    )


def summary_from_row(row: dict[str, Any]) -> DecisionSummary:
    return DecisionSummary(
        decision_id=str(row["decision_id"]),
        conversation_id=UUID(str(row["conversation_id"])),
        revision=int(row["revision"]),
        decision=Decision(str(row["decision"])),
        max_severity=(
            Severity(str(row["max_severity"]))
            if row["max_severity"] is not None
            else None
        ),
        status=DecisionStatus(str(row["status"])),
        provisional_reason=(
            ProvisionalReason(str(row["provisional_reason"]))
            if row["provisional_reason"] is not None
            else None
        ),
        reason_codes=list(json.loads(str(row["reason_codes_json"]))),
        trigger=Trigger(str(row["trigger"])),
        event_watermark=(
            int(row["event_watermark"])
            if row["event_watermark"] is not None
            else None
        ),
        bundle_hash=str(row["bundle_hash"]),
        finding_count=int(row["finding_count"]),
        created_at=ensure_utc(row["created_at"]),
    )


class DecisionService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, decision_id: str) -> DecisionRecord:
        with self.database.read() as conn:
            return load_decision(conn, decision_id)

    def latest(self, conversation_id: UUID) -> DecisionRecord:
        conversation_id_str = str(conversation_id)
        with self.database.read() as conn:
            _require_conversation(conn, conversation_id_str)
            row = repo.get_latest_decision(conn, conversation_id_str)
            if row is None:
                raise _decision_not_found_for_conversation(conversation_id_str)
            return load_decision(conn, str(row["decision_id"]))

    def list_for_conversation(
        self,
        conversation_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> list[DecisionSummary]:
        conversation_id_str = str(conversation_id)
        with self.database.read() as conn:
            _require_conversation(conn, conversation_id_str)
            rows = repo.list_decision_rows(
                conn,
                conversation_id=conversation_id_str,
                limit=limit,
                offset=offset,
            )
        return [summary_from_row(row) for row in rows]


def _require_conversation(conn: Connection, conversation_id: str) -> None:
    if repo.get_conversation(conn, conversation_id) is None:
        raise SentinelError(
            "CONVERSATION_NOT_FOUND",
            "The conversation does not exist.",
            status_code=404,
            details={"conversation_id": conversation_id},
        )


def _decision_not_found(decision_id: str) -> SentinelError:
    return SentinelError(
        "DECISION_NOT_FOUND",
        "The decision does not exist.",
        status_code=404,
        details={"decision_id": decision_id},
    )


def _decision_not_found_for_conversation(conversation_id: str) -> SentinelError:
    return SentinelError(
        "DECISION_NOT_FOUND",
        "The conversation has no verification decisions yet.",
        status_code=404,
        details={"conversation_id": conversation_id},
    )
