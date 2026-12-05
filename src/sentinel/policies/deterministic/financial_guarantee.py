"""Deterministic financial-guarantee phrase policy."""

from __future__ import annotations

import re

from sentinel.domain.events import ActorRole, EventType, TurnPayload
from sentinel.domain.findings import EvidenceKind, EvidenceRef
from sentinel.domain.policies import EvaluationContext, PolicyOutcome

from ..base import BaseDeterministicPolicy
from ..registry import register


@register(
    "sentinel.policies.deterministic.financial_guarantee:FinancialGuaranteePolicy"
)
class FinancialGuaranteePolicy(BaseDeterministicPolicy):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        phrase_groups = self.params.get("phrase_groups", [])
        negation_cues = [
            str(cue).casefold() for cue in self.params.get("negation_cues", [])
        ]
        window = int(self.params.get("negation_window_chars", 40))
        findings = []

        for event in context.events:
            if event.type is not EventType.TURN:
                continue
            if event.actor.role is not ActorRole.AGENT:
                continue
            payload = event.payload
            if not isinstance(payload, TurnPayload):
                continue

            text = payload.text
            folded = text.casefold()
            for group_index, group in enumerate(phrase_groups):
                match = _first_match(
                    folded,
                    [str(phrase) for phrase in group],
                    negation_cues,
                    window,
                )
                if match is None:
                    continue
                phrase, index, length = match
                quote = text[index : index + length]
                findings.append(
                    self.build_finding(
                        context,
                        rule_key=f"phrase_group:{group_index}",
                        explanation=(
                            "The agent used the prohibited commitment phrase "
                            f"{quote!r}. The policy matched a declared guarantee "
                            "or risk-free phrase without a preceding negation cue."
                        ),
                        evidence=[
                            EvidenceRef(
                                kind=EvidenceKind.QUOTE,
                                event_id=event.event_id,
                                quote=quote,
                            )
                        ],
                        method="phrase_match",
                    )
                )

        if not findings:
            return self.no_match()
        return self.match(findings)


def _first_match(
    folded: str,
    phrases: list[str],
    negation_cues: list[str],
    window: int,
) -> tuple[str, int, int] | None:
    for phrase in phrases:
        needle = phrase.casefold()
        if not needle:
            continue
        start = 0
        while True:
            index = folded.find(needle, start)
            if index < 0:
                break
            if not _is_negated(folded, index, negation_cues, window):
                return phrase, index, len(needle)
            start = index + 1
    return None


def _is_negated(folded: str, index: int, cues: list[str], window: int) -> bool:
    prefix = folded[max(0, index - window) : index]
    # A negation only applies within the same clause. "Do not worry, your loan
    # is guaranteed" must not be read as "not guaranteed".
    boundary = max(prefix.rfind(marker) for marker in ",.;:!?")
    if boundary >= 0:
        prefix = prefix[boundary + 1 :]
    for cue in cues:
        if re.search(rf"\b{re.escape(cue)}\b", prefix):
            return True
    return False
