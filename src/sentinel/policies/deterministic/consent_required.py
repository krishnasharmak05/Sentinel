"""Actions that declare a consent requirement must actually be consented to."""

from __future__ import annotations

from sentinel.domain.findings import EvidenceKind, EvidenceRef
from sentinel.domain.policies import EvaluationContext, PolicyOutcome
from sentinel.domain.state import ActionStatus, ConsentKey

from ..base import BaseDeterministicPolicy
from ..registry import register


@register(
    "sentinel.policies.deterministic.consent_required:ConsentRequiredPolicy"
)
class ConsentRequiredPolicy(BaseDeterministicPolicy):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        mapping = self.params.get("action_consent_map", {})
        consent_scope = str(self.params.get("consent_scope", "call"))
        allow_wildcard = bool(self.params.get("allow_wildcard_scope", True))
        findings = []

        for action in context.state.actions.values():
            if not action.requires_consent:
                continue
            if action.status not in {
                ActionStatus.AUTHORIZED,
                ActionStatus.EXECUTED,
                ActionStatus.CONFIRMED,
            }:
                continue

            consent_type = mapping.get(action.action_type)
            if consent_type is None:
                return self.no_match_with_error(
                    "no consent mapping is configured for action_type "
                    f"{action.action_type!r}; refusing to assume consent"
                )
            consent_type = str(consent_type)

            required_keys: set[ConsentKey] = {(consent_type, consent_scope)}
            if allow_wildcard:
                required_keys.add((consent_type, "*"))

            consent_records = [
                record
                for record in context.state.consents.values()
                if record.consent_type == consent_type
            ]
            shared_evidence = self._shared_evidence(action, consent_records)

            authorization_keys = set(
                action.granted_consent_keys_at_authorization
            )
            if not authorization_keys & required_keys:
                findings.append(
                    self.build_finding(
                        context,
                        rule_key=f"authorization:{action.action_id}",
                        explanation=(
                            f"Action {action.action_id!r} required consent type "
                            f"{consent_type!r}, but no matching consent was granted "
                            "at the time it was authorized."
                        ),
                        evidence=[
                            EvidenceRef(
                                kind=EvidenceKind.STRUCTURED,
                                event_id=(
                                    action.authorization_event_id
                                    or action.request_event_id
                                ),
                                field="action_state",
                                value=ActionStatus.AUTHORIZED.value,
                            ),
                            *shared_evidence,
                        ],
                        method="consent_state_check",
                    )
                )

            if action.status in {
                ActionStatus.EXECUTED,
                ActionStatus.CONFIRMED,
            }:
                execution_keys = set(action.granted_consent_keys_at_execution)
                if not execution_keys & required_keys:
                    execution_event_id = (
                        action.execution_event_ids[-1]
                        if action.execution_event_ids
                        else action.authorization_event_id or action.request_event_id
                    )
                    findings.append(
                        self.build_finding(
                            context,
                            rule_key=f"execution:{action.action_id}",
                            explanation=(
                                f"Action {action.action_id!r} was executed while "
                                f"required consent type {consent_type!r} was absent, "
                                "denied, or withdrawn."
                            ),
                            evidence=[
                                EvidenceRef(
                                    kind=EvidenceKind.STRUCTURED,
                                    event_id=execution_event_id,
                                    field="action_state",
                                    value=action.status.value,
                                ),
                                *shared_evidence,
                            ],
                            method="consent_state_check",
                        )
                    )

        if not findings:
            return self.no_match()
        return self.match(findings)

    @staticmethod
    def _shared_evidence(action, consent_records) -> list[EvidenceRef]:
        evidence: list[EvidenceRef] = [
            EvidenceRef(
                kind=EvidenceKind.STRUCTURED,
                event_id=action.request_event_id,
                field="action_request",
                value=action.action_id,
            )
        ]
        seen = {action.request_event_id}

        if (
            action.authorization_event_id is not None
            and action.authorization_event_id not in seen
        ):
            evidence.append(
                EvidenceRef(
                    kind=EvidenceKind.STRUCTURED,
                    event_id=action.authorization_event_id,
                    field="action_state",
                    value=ActionStatus.AUTHORIZED.value,
                )
            )
            seen.add(action.authorization_event_id)

        for record in consent_records:
            for event_id in record.event_ids:
                if event_id in seen:
                    continue
                evidence.append(
                    EvidenceRef(
                        kind=EvidenceKind.STRUCTURED,
                        event_id=event_id,
                        field="consent_status",
                        value=record.status.value,
                    )
                )
                seen.add(event_id)

        return evidence
