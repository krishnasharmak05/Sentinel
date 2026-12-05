"""Evaluator base class and deterministic outcome helpers."""

from __future__ import annotations

from collections.abc import Sequence

from sentinel.domain.findings import (
    DetectorKind,
    DetectorRef,
    EvidenceRef,
    Finding,
    FindingStatus,
    deterministic_finding_id,
)
from sentinel.domain.policies import (
    EvaluationContext,
    PolicyDefinition,
    PolicyOutcome,
    PolicyOutcomeStatus,
)


class BaseDeterministicPolicy:
    """Base for policy evaluators that do not call a model or the network."""

    def __init__(self, definition: PolicyDefinition) -> None:
        self.definition = definition
        self.params = definition.evaluator.params

    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        raise NotImplementedError

    def no_match(self) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.definition.id,
            policy_version=self.definition.version,
            status=PolicyOutcomeStatus.NO_MATCH,
        )

    def match(self, findings: Sequence[Finding]) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.definition.id,
            policy_version=self.definition.version,
            status=PolicyOutcomeStatus.MATCH,
            findings=tuple(findings),
        )

    def no_match_with_error(self, message: str) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=self.definition.id,
            policy_version=self.definition.version,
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
        method: str,
        title: str | None = None,
        status: FindingStatus = FindingStatus.CONFIRMED,
        confidence: float | None = None,
    ) -> Finding:
        if not evidence:
            raise ValueError("a finding must include at least one evidence reference")
        evidence_ids = [item.event_id for item in evidence]
        for item in evidence:
            evidence_ids.extend(item.source_event_ids)
        finding_id = deterministic_finding_id(
            policy_id=self.definition.id,
            policy_version=self.definition.version,
            conversation_id=context.conversation_id,
            rule_key=rule_key,
            evidence_event_ids=evidence_ids,
        )
        return Finding(
            finding_id=finding_id,
            policy_id=self.definition.id,
            policy_version=self.definition.version,
            category=self.definition.category,
            severity=self.definition.severity,
            status=status,
            confidence=confidence if status is FindingStatus.POTENTIAL else None,
            title=title or self.definition.title,
            explanation=explanation,
            evidence=list(evidence),
            detector=DetectorRef(
                kind=DetectorKind.DETERMINISTIC,
                ref=self.definition.evaluator.ref,
                version=self.definition.evaluator.version,
                method=method,
            ),
        )
