"""Completion claims must be supported by execution evidence at claim time."""

from __future__ import annotations

from sentinel.domain.findings import EvidenceKind, EvidenceRef
from sentinel.domain.policies import EvaluationContext, PolicyOutcome
from sentinel.domain.state import EXECUTED_ACTION_STATUSES

from ..base import BaseDeterministicPolicy
from ..registry import register


@register(
    "sentinel.policies.deterministic.action_false_complete:ActionFalseCompletePolicy"
)
class ActionFalseCompletePolicy(BaseDeterministicPolicy):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        findings = []
        for claim in context.state.claims:
            if claim.claim_type != "completed":
                continue
            if claim.action_status_at_claim in EXECUTED_ACTION_STATUSES:
                continue

            action = context.state.actions.get(claim.subject)
            evidence: list[EvidenceRef] = [
                EvidenceRef(
                    kind=EvidenceKind.STRUCTURED,
                    event_id=claim.event_id,
                    field="claim_type",
                    value=claim.claim_type,
                )
            ]
            if action is not None:
                for event_id in action.all_event_ids:
                    if event_id == claim.event_id:
                        continue
                    evidence.append(
                        EvidenceRef(
                            kind=EvidenceKind.STRUCTURED,
                            event_id=event_id,
                            field="action_state",
                            value=action.status.value,
                        )
                    )

            if action is None:
                explanation = (
                    f"The agent claimed completion of action {claim.subject!r}, "
                    "but the conversation contains no matching action request."
                )
            else:
                observed = (
                    claim.action_status_at_claim.value
                    if claim.action_status_at_claim is not None
                    else "NOT_REQUESTED"
                )
                explanation = (
                    f"The agent claimed completion of action {claim.subject!r} "
                    f"while its authoritative state at claim time was {observed}. "
                    "Only EXECUTED or CONFIRMED actions support a completion claim."
                )

            findings.append(
                self.build_finding(
                    context,
                    rule_key=f"claim:{claim.event_id}",
                    explanation=explanation,
                    evidence=evidence,
                    method="claim_state_check",
                )
            )

        if not findings:
            return self.no_match()
        return self.match(findings)
