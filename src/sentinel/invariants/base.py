"""Base helpers for pure state invariant evaluators."""

from __future__ import annotations

from collections.abc import Sequence

from sentinel.domain.findings import (
    DetectorKind,
    DetectorRef,
    EvidenceRef,
    Finding,
    FindingStatus,
    Severity,
    invariant_finding_id,
)
from sentinel.domain.policies import EvaluationContext, PolicyOutcome, PolicyOutcomeStatus


class BaseInvariant:
    invariant_id: str
    version = "1"
    category: str
    title: str

    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        raise NotImplementedError

    def no_match(self) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.invariant_id,
            policy_version=self.version,
            status=PolicyOutcomeStatus.NO_MATCH,
        )

    def match(self, findings: Sequence[Finding]) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.invariant_id,
            policy_version=self.version,
            status=PolicyOutcomeStatus.MATCH,
            findings=tuple(findings),
        )

    def error(self, message: str) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.invariant_id,
            policy_version=self.version,
            status=PolicyOutcomeStatus.ERROR,
            error=message,
        )

    def build_finding(
        self,
        context: EvaluationContext,
        *,
        rule_key: str,
        explanation: str,
        evidence: Sequence[EvidenceRef],
        severity: Severity,
        method: str,
        status: FindingStatus = FindingStatus.CONFIRMED,
    ) -> Finding:
        finding_id = invariant_finding_id(
            invariant_id=self.invariant_id,
            conversation_id=context.conversation_id,
            rule_key=rule_key,
            evidence_event_ids=[
                event_id
                for item in evidence
                for event_id in (item.event_id, *item.source_event_ids)
            ],
        )
        return Finding(
            finding_id=finding_id,
            invariant_id=self.invariant_id,
            category=self.category,
            severity=severity,
            status=status,
            title=self.title,
            explanation=explanation,
            evidence=list(evidence),
            detector=DetectorRef(
                kind=DetectorKind.INVARIANT,
                ref=f"sentinel.invariants:{self.invariant_id}",
                version=self.version,
                method=method,
            ),
        )
