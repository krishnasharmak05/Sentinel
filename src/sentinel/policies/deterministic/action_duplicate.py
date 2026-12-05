"""Conflicting, duplicate, or structurally invalid action state."""

from __future__ import annotations

from sentinel.domain.findings import EvidenceKind, EvidenceRef
from sentinel.domain.policies import EvaluationContext, PolicyOutcome

from ..base import BaseDeterministicPolicy
from ..registry import register


@register(
    "sentinel.policies.deterministic.action_duplicate:ActionDuplicatePolicy"
)
class ActionDuplicatePolicy(BaseDeterministicPolicy):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        findings = []
        for issue in context.state.action_issues:
            evidence = [
                EvidenceRef(
                    kind=EvidenceKind.STRUCTURED,
                    event_id=issue.event_id,
                    field="transition_issue",
                    value=issue.code,
                )
            ]
            for related_event_id in issue.related_event_ids:
                if related_event_id == issue.event_id:
                    continue
                evidence.append(
                    EvidenceRef(
                        kind=EvidenceKind.STRUCTURED,
                        event_id=related_event_id,
                        field="related_action_event",
                        value=issue.action_id,
                    )
                )

            findings.append(
                self.build_finding(
                    context,
                    rule_key=f"issue:{issue.code}:{issue.event_id}",
                    explanation=issue.detail,
                    evidence=evidence,
                    method="transition_issue",
                )
            )

        if not findings:
            return self.no_match()
        return self.match(findings)
