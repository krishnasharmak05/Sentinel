"""State anomalies are authoritative invariant findings."""

from __future__ import annotations

from sentinel.domain.findings import EvidenceKind, EvidenceRef, Severity
from sentinel.domain.policies import EvaluationContext, PolicyOutcome

from .base import BaseInvariant
from .registry import register


@register("sentinel.invariants.state_anomaly:StateAnomalyInvariant")
class StateAnomalyInvariant(BaseInvariant):
    invariant_id = "STATE-ANOMALY-001"
    category = "state_anomaly"
    title = "Conversation state transition anomaly"

    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        findings = []
        for issue in context.state.conversation_issues:
            evidence = [
                EvidenceRef(
                    kind=EvidenceKind.STRUCTURED,
                    event_id=issue.event_id,
                    field="transition_issue",
                    value=issue.code,
                )
            ]
            evidence.extend(
                EvidenceRef(
                    kind=EvidenceKind.STRUCTURED,
                    event_id=event_id,
                    field="related_event",
                    value=issue.code,
                )
                for event_id in issue.related_event_ids
                if event_id != issue.event_id
            )
            findings.append(
                self.build_finding(
                    context,
                    rule_key=f"issue:{issue.code}:{issue.event_id}",
                    explanation=issue.detail,
                    evidence=evidence,
                    severity=Severity.HIGH,
                    method="conversation_transition_issue",
                )
            )
        return self.match(findings) if findings else self.no_match()
