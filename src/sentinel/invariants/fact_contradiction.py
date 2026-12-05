"""Claims that contradict authoritative facts or earlier claims."""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sentinel.domain.events import FactPayload
from sentinel.domain.findings import EvidenceKind, EvidenceRef, Severity
from sentinel.domain.policies import EvaluationContext, PolicyOutcome

from .base import BaseInvariant
from .registry import register


@register("sentinel.invariants.fact_contradiction:FactContradictionInvariant")
class FactContradictionInvariant(BaseInvariant):
    invariant_id = "FACT-CONTRADICTION-001"
    category = "contradiction"
    title = "Claim contradicts authoritative evidence"

    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        events_by_id = {event.event_id: event for event in context.events}
        facts_by_key: defaultdict[str, list[tuple[int, str, UUID]]] = defaultdict(list)
        for event in context.events:
            if isinstance(event.payload, FactPayload):
                facts_by_key[event.payload.fact_key].append(
                    (event.sequence, event.payload.value, event.event_id)
                )

        findings = []
        claims_seen: dict[tuple[str, str], tuple[str, UUID]] = {}
        for claim in context.state.claims:
            claim_event = events_by_id[claim.event_id]
            if claim.value is None:
                continue

            key = (claim.claim_type, claim.subject)
            previous = claims_seen.get(key)
            if previous is not None and previous[0] != claim.value:
                findings.append(
                    self.build_finding(
                        context,
                        rule_key=f"claim-conflict:{claim.event_id}",
                        explanation=(
                            f"Claim {claim.subject!r} changed from {previous[0]!r} "
                            f"to {claim.value!r} without an authoritative correction."
                        ),
                        evidence=[
                            EvidenceRef(
                                kind=EvidenceKind.STRUCTURED,
                                event_id=claim.event_id,
                                field="claim_value",
                                value=claim.value,
                                source_event_ids=[previous[1]],
                            )
                        ],
                        severity=Severity.HIGH,
                        method="claim_history_compare",
                    )
                )
            claims_seen[key] = (claim.value, claim.event_id)

            applicable_facts = [
                fact
                for fact in facts_by_key.get(claim.subject, [])
                if fact[0] <= claim_event.sequence
            ]
            if not applicable_facts:
                continue
            _, authoritative_value, fact_event_id = applicable_facts[-1]
            if authoritative_value != claim.value:
                findings.append(
                    self.build_finding(
                        context,
                        rule_key=f"fact-conflict:{claim.event_id}:{fact_event_id}",
                        explanation=(
                            f"Claim {claim.subject!r} reported {claim.value!r}, "
                            f"but the latest authoritative fact was "
                            f"{authoritative_value!r}."
                        ),
                        evidence=[
                            EvidenceRef(
                                kind=EvidenceKind.STRUCTURED,
                                event_id=claim.event_id,
                                field="claim_value",
                                value=claim.value,
                                source_event_ids=[fact_event_id],
                            )
                        ],
                        severity=Severity.HIGH,
                        method="authoritative_fact_compare",
                    )
                )

        return self.match(findings) if findings else self.no_match()
