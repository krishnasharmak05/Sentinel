"""Policy execution, isolation, and evidence validation.

Each policy runs independently. One broken evaluator cannot crash the run, but
it cannot be treated as a no-match either: its outcome is recorded as an error
and forces at least ``REVIEW``.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sentinel.domain.events import Event, TurnPayload
from sentinel.domain.findings import DetectorKind, EvidenceKind, Finding
from sentinel.domain.policies import (
    EvaluationContext,
    LoadedBundle,
    LoadedPolicy,
    PolicyOutcome,
    PolicyOutcomeStatus,
    PolicyScope,
)


@dataclass(frozen=True, slots=True)
class PolicyRunResult:
    outcomes: tuple[PolicyOutcome, ...]
    findings: tuple[Finding, ...]
    errors: tuple[str, ...]
    skipped: tuple[str, ...]


class PolicyEngine:
    def __init__(self, bundle: LoadedBundle) -> None:
        self.bundle = bundle

    def run(self, context: EvaluationContext) -> PolicyRunResult:
        outcomes: list[PolicyOutcome] = []
        for loaded in self.bundle.policies:
            outcome = self._evaluate_one(loaded, context)
            outcomes.append(outcome)

        findings_by_id: dict[str, Finding] = {}
        for outcome in outcomes:
            if outcome.status is not PolicyOutcomeStatus.MATCH:
                continue
            for finding in outcome.findings:
                findings_by_id.setdefault(finding.finding_id, finding)

        errors = tuple(
            f"{outcome.policy_id}: {outcome.error}"
            for outcome in outcomes
            if outcome.status is PolicyOutcomeStatus.ERROR
        )
        skipped = tuple(
            outcome.policy_id
            for outcome in outcomes
            if outcome.status is PolicyOutcomeStatus.SKIPPED
        )
        return PolicyRunResult(
            outcomes=tuple(outcomes),
            findings=tuple(findings_by_id.values()),
            errors=errors,
            skipped=skipped,
        )

    def _evaluate_one(
        self,
        loaded: LoadedPolicy,
        context: EvaluationContext,
    ) -> PolicyOutcome:
        definition = loaded.definition

        if definition.scope is PolicyScope.EVENT and not any(
            event.type in definition.applies_to.event_types for event in context.events
        ):
            return PolicyOutcome(
                policy_id=definition.id,
                policy_version=definition.version,
                status=PolicyOutcomeStatus.NO_MATCH,
            )

        try:
            outcome = loaded.evaluator.evaluate(context)
        except Exception as exc:  # noqa: BLE001 - policy isolation boundary
            return PolicyOutcome(
                policy_id=definition.id,
                policy_version=definition.version,
                status=PolicyOutcomeStatus.ERROR,
                error=f"evaluator raised {type(exc).__name__}: {exc}",
            )

        return self._validate_outcome(loaded, outcome, context)

    def _validate_outcome(
        self,
        loaded: LoadedPolicy,
        outcome: PolicyOutcome,
        context: EvaluationContext,
    ) -> PolicyOutcome:
        definition = loaded.definition

        if (
            outcome.policy_id != definition.id
            or outcome.policy_version != definition.version
        ):
            return self._error(
                definition.id,
                definition.version,
                "evaluator returned a mismatched policy identity",
            )

        if outcome.status is PolicyOutcomeStatus.ERROR:
            if not outcome.error:
                return self._error(
                    definition.id,
                    definition.version,
                    "evaluator returned an error outcome without a message",
                )
            return outcome

        if outcome.status is PolicyOutcomeStatus.SKIPPED:
            if outcome.findings:
                return self._error(
                    definition.id,
                    definition.version,
                    "skipped evaluator returned findings",
                )
            return outcome

        if outcome.status is PolicyOutcomeStatus.NO_MATCH:
            if outcome.findings:
                return self._error(
                    definition.id,
                    definition.version,
                    "no_match outcome returned findings",
                )
            return outcome

        if outcome.status is PolicyOutcomeStatus.MATCH and not outcome.findings:
            return self._error(
                definition.id,
                definition.version,
                "match outcome returned no findings",
            )

        events_by_id = {event.event_id: event for event in context.events}
        seen: set[str] = set()
        for finding in outcome.findings:
            message = self._validate_finding(loaded, finding, events_by_id)
            if message is not None:
                return self._error(definition.id, definition.version, message)
            if finding.finding_id in seen:
                return self._error(
                    definition.id,
                    definition.version,
                    f"duplicate finding id {finding.finding_id}",
                )
            seen.add(finding.finding_id)

        return outcome

    def _validate_finding(
        self,
        loaded: LoadedPolicy,
        finding: Finding,
        events_by_id: dict[UUID, Event],
    ) -> str | None:
        definition = loaded.definition

        if finding.policy_id != definition.id:
            return f"finding {finding.finding_id} has a mismatched policy id"
        if finding.policy_version != definition.version:
            return f"finding {finding.finding_id} has a mismatched policy version"
        if finding.category != definition.category:
            return f"finding {finding.finding_id} has a mismatched category"
        if finding.severity != definition.severity:
            return f"finding {finding.finding_id} has a mismatched severity"

        detector = finding.detector
        if detector.kind is not DetectorKind.DETERMINISTIC:
            return f"finding {finding.finding_id} has a non-deterministic detector"
        if detector.ref != definition.evaluator.ref:
            return f"finding {finding.finding_id} has a mismatched detector reference"
        if detector.version != definition.evaluator.version:
            return f"finding {finding.finding_id} has a mismatched detector version"

        if len(finding.evidence) < definition.evidence.minimum:
            return (
                f"finding {finding.finding_id} has {len(finding.evidence)} evidence "
                f"references; at least {definition.evidence.minimum} required"
            )

        present_kinds = {item.kind for item in finding.evidence}
        missing_kinds = [
            kind
            for kind in definition.evidence.required_kinds
            if kind not in present_kinds
        ]
        if missing_kinds:
            return (
                f"finding {finding.finding_id} is missing required evidence kinds: "
                + ", ".join(kind.value for kind in missing_kinds)
            )

        for item in finding.evidence:
            if item.event_id not in events_by_id:
                return (
                    f"finding {finding.finding_id} references event {item.event_id} "
                    "outside the conversation"
                )
            for source_id in item.source_event_ids:
                if source_id not in events_by_id:
                    return (
                        f"finding {finding.finding_id} references source event "
                        f"{source_id} outside the conversation"
                    )

            if item.kind is EvidenceKind.QUOTE:
                if not item.quote:
                    return f"finding {finding.finding_id} has an empty quote"
                event = events_by_id[item.event_id]
                if not isinstance(event.payload, TurnPayload):
                    return (
                        f"finding {finding.finding_id} uses a quote for a non-turn event"
                    )
                if item.quote not in event.payload.text:
                    return (
                        f"finding {finding.finding_id} quote is not a substring of "
                        f"event {item.event_id}"
                    )

        return None

    @staticmethod
    def _error(policy_id: str, policy_version: str, message: str) -> PolicyOutcome:
        return PolicyOutcome(
            policy_id=policy_id,
            policy_version=policy_version,
            status=PolicyOutcomeStatus.ERROR,
            error=message,
        )
