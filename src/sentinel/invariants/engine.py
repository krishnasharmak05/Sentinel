"""Isolated execution and evidence validation for state invariants."""

from __future__ import annotations

from dataclasses import dataclass

from sentinel.domain.findings import DetectorKind, EvidenceKind, Finding
from sentinel.domain.policies import (
    EvaluationContext,
    PolicyOutcome,
    PolicyOutcomeStatus,
)

from .registry import resolve


@dataclass(frozen=True, slots=True)
class InvariantRunResult:
    outcomes: tuple[PolicyOutcome, ...]
    findings: tuple[Finding, ...]
    errors: tuple[str, ...]
    skipped: tuple[str, ...]


class InvariantEngine:
    def __init__(
        self,
        refs: tuple[str, ...] = (
            "sentinel.invariants.fact_contradiction:FactContradictionInvariant",
            "sentinel.invariants.state_anomaly:StateAnomalyInvariant",
        ),
    ) -> None:
        self.refs = refs

    def run(self, context: EvaluationContext) -> InvariantRunResult:
        outcomes: list[PolicyOutcome] = []
        for ref in self.refs:
            try:
                invariant_class = resolve(ref)
                invariant = invariant_class()
                outcome = invariant.evaluate(context)
            except Exception as exc:  # noqa: BLE001 - isolation boundary
                outcome = PolicyOutcome(
                    policy_id=ref,
                    policy_version="unknown",
                    status=PolicyOutcomeStatus.ERROR,
                    error=f"evaluator raised {type(exc).__name__}: {exc}",
                )
            outcomes.append(self._validate(outcome, context))

        findings_by_id: dict[str, Finding] = {}
        for outcome in outcomes:
            for finding in outcome.findings:
                findings_by_id.setdefault(finding.finding_id, finding)
        return InvariantRunResult(
            outcomes=tuple(outcomes),
            findings=tuple(findings_by_id.values()),
            errors=tuple(
                f"{outcome.policy_id}: {outcome.error}"
                for outcome in outcomes
                if outcome.status is PolicyOutcomeStatus.ERROR
            ),
            skipped=tuple(
                outcome.policy_id
                for outcome in outcomes
                if outcome.status is PolicyOutcomeStatus.SKIPPED
            ),
        )

    def _validate(
        self,
        outcome: PolicyOutcome,
        context: EvaluationContext,
    ) -> PolicyOutcome:
        if outcome.status is PolicyOutcomeStatus.ERROR:
            return outcome if outcome.error else PolicyOutcome(
                policy_id=outcome.policy_id,
                policy_version=outcome.policy_version,
                status=PolicyOutcomeStatus.ERROR,
                error="invariant returned an error without a message",
            )
        if outcome.status is not PolicyOutcomeStatus.MATCH:
            return outcome
        if not outcome.findings:
            return PolicyOutcome(
                policy_id=outcome.policy_id,
                policy_version=outcome.policy_version,
                status=PolicyOutcomeStatus.ERROR,
                error="invariant match returned no findings",
            )

        events_by_id = {event.event_id: event for event in context.events}
        for finding in outcome.findings:
            if (
                finding.invariant_id != outcome.policy_id
                or finding.policy_id is not None
                or finding.detector.kind is not DetectorKind.INVARIANT
            ):
                return self._error(outcome, "invariant finding identity is invalid")
            for evidence in finding.evidence:
                if evidence.event_id not in events_by_id:
                    return self._error(
                        outcome,
                        "invariant evidence references an unknown event",
                    )
                if any(
                    source_id not in events_by_id
                    for source_id in evidence.source_event_ids
                ):
                    return self._error(
                        outcome,
                        "invariant evidence has an unknown source event",
                    )
                if evidence.kind is EvidenceKind.QUOTE:
                    return self._error(outcome, "invariants may not emit quote evidence")
        return outcome

    @staticmethod
    def _error(outcome: PolicyOutcome, message: str) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=outcome.policy_id,
            policy_version=outcome.policy_version,
            status=PolicyOutcomeStatus.ERROR,
            error=message,
        )
