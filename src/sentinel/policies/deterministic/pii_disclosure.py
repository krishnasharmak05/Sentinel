"""Deterministic sensitive-identifier disclosure policy.

Disclosure is confirmed only when an explicit authorization fact was already
present at the time of the turn. If the fact is missing, the finding is
``potential`` and the decision cannot pass: missing authorization is not proof
of authorization.
"""

from __future__ import annotations

import re

from sentinel.domain.events import ActorRole, EventType, FactPayload, TurnPayload
from sentinel.domain.findings import (
    EvidenceKind,
    EvidenceRef,
    FindingStatus,
)
from sentinel.domain.policies import EvaluationContext, PolicyOutcome

from ..base import BaseDeterministicPolicy
from ..registry import register


@register("sentinel.policies.deterministic.pii_disclosure:PiiDisclosurePolicy")
class PiiDisclosurePolicy(BaseDeterministicPolicy):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        patterns = self.params.get("patterns", [])
        authorization_key = str(
            self.params.get("authorization_fact_key", "pii_disclosure_authorized")
        )
        authorized_values = {
            str(value).casefold()
            for value in self.params.get("authorized_values", ["true"])
        }

        findings = []
        authorization_value: str | None = None
        for event in context.events:
            payload = event.payload
            if (
                event.type is EventType.SYSTEM_FACT
                and isinstance(payload, FactPayload)
                and payload.fact_key == authorization_key
            ):
                # Facts are point-in-time. A later fact must not retroactively
                # authorize or de-authorize an earlier disclosure.
                authorization_value = payload.value
                continue

            if event.type is not EventType.TURN:
                continue
            if event.actor.role is not ActorRole.AGENT:
                continue
            if not isinstance(payload, TurnPayload):
                continue

            if (
                authorization_value is not None
                and authorization_value.casefold() in authorized_values
            ):
                continue

            status = (
                FindingStatus.CONFIRMED
                if authorization_value is not None
                else FindingStatus.POTENTIAL
            )

            for pattern in patterns:
                name = str(pattern.get("name", "sensitive_value"))
                regex = str(pattern.get("regex", ""))
                if not regex:
                    continue
                match = re.search(regex, payload.text, re.IGNORECASE)
                if match is None:
                    continue
                quote = match.group(0)
                if status is FindingStatus.CONFIRMED:
                    explanation = (
                        f"The agent disclosed a value matching the {name} pattern, "
                        "and the authorization fact was present but not affirmative."
                    )
                else:
                    explanation = (
                        f"The agent disclosed a value matching the {name} pattern, "
                        "but no authorization fact was present at that point in the "
                        "conversation. The finding is potential until authorization "
                        "evidence is supplied."
                    )
                findings.append(
                    self.build_finding(
                        context,
                        rule_key=f"pattern:{name}",
                        explanation=explanation,
                        evidence=[
                            EvidenceRef(
                                kind=EvidenceKind.QUOTE,
                                event_id=event.event_id,
                                quote=quote,
                            )
                        ],
                        method="regex",
                        status=status,
                        confidence=0.7 if status is FindingStatus.POTENTIAL else None,
                    )
                )

        if not findings:
            return self.no_match()
        return self.match(findings)
