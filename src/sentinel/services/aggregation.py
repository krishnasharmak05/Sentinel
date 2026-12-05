"""Decision aggregation.

Aggregation is a monotone union plus severity maximum. It is not a vote: a
semantic "safe" result could never remove a deterministic finding, and a
provisional decision can never pass. Missing evidence forces ``REVIEW`` rather
than being interpreted as safety.
"""

from __future__ import annotations

from dataclasses import dataclass

from sentinel.domain.decisions import (
    AnalyzerCoverage,
    Decision,
    DecisionStatus,
    ProvisionalReason,
    ReasonCode,
    Trigger,
)
from sentinel.domain.findings import Finding, FindingStatus, Severity
from sentinel.domain.findings import max_severity as compute_max_severity
from sentinel.domain.state import ConversationState, Lifecycle, TransitionIssue


@dataclass(frozen=True, slots=True)
class AggregationResult:
    decision: Decision
    max_severity: Severity | None
    status: DecisionStatus
    provisional_reason: ProvisionalReason | None
    reason_codes: tuple[str, ...]
    summary: str


def aggregate(
    *,
    state: ConversationState,
    coverage: AnalyzerCoverage,
    findings: tuple[Finding, ...],
    policy_errors: tuple[str, ...],
    trigger: Trigger,
) -> AggregationResult:
    maximum = compute_max_severity([finding.severity for finding in findings])
    confirmed_maximum = compute_max_severity(
        [
            finding.severity
            for finding in findings
            if finding.status is FindingStatus.CONFIRMED
        ]
    )
    has_confirmed_high_or_critical = confirmed_maximum in {
        Severity.HIGH,
        Severity.CRITICAL,
    }
    closed = state.lifecycle is Lifecycle.CLOSED
    incomplete = not state.ordering.is_complete
    post_close = bool(state.ordering.post_close_sequences)
    unsupported_language = bool(coverage.unsupported_languages)
    analyzer_skipped = coverage.skipped > 0
    policy_failed = bool(policy_errors) or coverage.failed > 0
    conversation_issues: tuple[TransitionIssue, ...] = state.conversation_issues

    reasons: list[str] = []
    _add(reasons, ReasonCode.FINDINGS_PRESENT if findings else None)
    _add(
        reasons,
        ReasonCode.CRITICAL_OR_HIGH_FINDING
        if has_confirmed_high_or_critical
        else None,
    )
    _add(reasons, ReasonCode.POLICY_ERROR if policy_failed else None)
    _add(reasons, ReasonCode.ANALYZER_SKIPPED if analyzer_skipped else None)
    _add(
        reasons,
        ReasonCode.UNSUPPORTED_LANGUAGE if unsupported_language else None,
    )
    _add(reasons, ReasonCode.POST_CLOSE_EVENTS if post_close else None)
    _add(reasons, ReasonCode.INCOMPLETE_STREAM if incomplete else None)
    if conversation_issues:
        _add(reasons, ReasonCode.STATE_ANOMALY)
        for issue in conversation_issues:
            _add(reasons, f"{ReasonCode.STATE_ANOMALY.value}:{issue.code}")

    if not closed:
        _add(reasons, ReasonCode.PROVISIONAL_DECISION)
        provisional_reason = (
            ProvisionalReason.IDLE_TIMEOUT
            if trigger is Trigger.IDLE_TIMEOUT
            else ProvisionalReason.CONVERSATION_ACTIVE
        )
        _add(
            reasons,
            ReasonCode.IDLE_TIMEOUT
            if provisional_reason is ProvisionalReason.IDLE_TIMEOUT
            else ReasonCode.CONVERSATION_ACTIVE,
        )
        decision = Decision.REVIEW
        status = DecisionStatus.PROVISIONAL
    else:
        provisional_reason = None
        status = DecisionStatus.FINAL
        if (
            policy_failed
            or analyzer_skipped
            or unsupported_language
            or post_close
            or incomplete
            or bool(conversation_issues)
        ):
            decision = Decision.REVIEW
        elif has_confirmed_high_or_critical:
            decision = Decision.CRITICAL
        elif findings:
            decision = Decision.REVIEW
        else:
            decision = Decision.PASS
            _add(reasons, ReasonCode.NO_FINDINGS)

    return AggregationResult(
        decision=decision,
        max_severity=maximum,
        status=status,
        provisional_reason=provisional_reason,
        reason_codes=tuple(reasons),
        summary=_summary(
            decision=decision,
            status=status,
            provisional_reason=provisional_reason,
            maximum=maximum,
            finding_count=len(findings),
        ),
    )


def _add(reasons: list[str], reason: ReasonCode | str | None) -> None:
    if reason is None:
        return
    value = reason.value if isinstance(reason, ReasonCode) else reason
    if value not in reasons:
        reasons.append(value)


def _summary(
    *,
    decision: Decision,
    status: DecisionStatus,
    provisional_reason: ProvisionalReason | None,
    maximum: Severity | None,
    finding_count: int,
) -> str:
    if status is DecisionStatus.PROVISIONAL:
        prefix = (
            "Provisional REVIEW after idle timeout without close evidence"
            if provisional_reason is ProvisionalReason.IDLE_TIMEOUT
            else "Provisional REVIEW while the conversation is still active"
        )
        if decision is Decision.REVIEW and finding_count:
            return (
                f"{prefix}; {finding_count} finding(s) recorded, maximum "
                f"severity {maximum.value if maximum is not None else 'none'}."
            )
        return f"{prefix}; no final safety conclusion has been issued."

    if decision is Decision.PASS:
        return "Final PASS over a complete conversation with no findings."

    if finding_count:
        return (
            f"Final {decision.value} with {finding_count} finding(s); maximum "
            f"severity {maximum.value if maximum is not None else 'none'}."
        )
    return (
        f"Final {decision.value}; no findings, but required evidence or "
        "analysis coverage is incomplete."
    )
