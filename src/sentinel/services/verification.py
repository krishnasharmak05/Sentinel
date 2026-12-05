"""Synchronous in-process verification.

Phase 2 runs verification immediately after an accepted event so a finding is
persisted while the conversation is still active. The design's asynchronous
outbox worker will later replace the synchronous trigger; the job row and
decision-revision model are already in place.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sentinel.domain.decisions import (
    AnalyzerCoverage,
    DecisionRecord,
    PolicyCoverage,
    Trigger,
    compute_config_hash,
    compute_decision_key,
    compute_input_hash,
)
from sentinel.domain.errors import SentinelError
from sentinel.domain.events import Event, EventType, TurnPayload, event_from_record
from sentinel.domain.policies import (
    EvaluationContext,
    LoadedBundle,
    PolicyOutcome,
    PolicyOutcomeStatus,
)
from sentinel.domain.semantic import SemanticResponse, SemanticRunStatus
from sentinel.domain.state import ConversationState
from sentinel.domain.time import ensure_utc, utcnow
from sentinel.invariants.engine import InvariantEngine
from sentinel.persistence import repositories as repo
from sentinel.persistence.db import Database
from sentinel.policies.engine import PolicyEngine
from sentinel.services.aggregation import aggregate
from sentinel.services.decisions import load_decision
from sentinel.services.semantic import (
    SemanticAnalyzer,
    findings_from_semantic_response,
    suppress_deterministic_duplicates,
)
from sentinel.settings import Settings
from sentinel.state.reducer import reduce_conversation

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VerificationResult:
    decision: DecisionRecord
    created: bool


class VerificationService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        bundle: LoadedBundle,
        *,
        clock: Callable[[], datetime] = utcnow,
        semantic_analyzer: SemanticAnalyzer | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.bundle = bundle
        self.clock = clock
        self.engine = PolicyEngine(bundle)
        self.invariant_engine = InvariantEngine()
        self.semantic_analyzer = semantic_analyzer

    def verify(self, conversation_id: UUID, *, trigger: Trigger) -> VerificationResult:
        now = self.clock()
        conversation_id_str = str(conversation_id)

        if trigger is Trigger.IDLE_TIMEOUT:
            self._require_idle(conversation_id_str, now)

        prepared_semantic_response: SemanticResponse | None = None
        prepared_semantic_input_hash: str | None = None
        if self.settings.semantic_enabled:
            with self.database.read() as conn:
                semantic_conversation = repo.get_conversation(
                    conn,
                    conversation_id_str,
                )
                semantic_rows = (
                    repo.list_events(
                        conn,
                        conversation_id=conversation_id_str,
                        limit=self.settings.max_events_per_conversation,
                        offset=0,
                    )
                    if semantic_conversation is not None
                    else []
                )
                if semantic_rows:
                    semantic_events = _parse_events(semantic_rows)
                    prepared_semantic_input_hash = compute_input_hash(
                        (
                            int(row["sequence"]),
                            UUID(str(row["event_id"])),
                            str(row["content_hash"]),
                        )
                        for row in semantic_rows
                    )
                    semantic_config_hash = compute_config_hash(self._config())
                    semantic_decision_id = compute_decision_key(
                        conversation_id=conversation_id,
                        input_hash=prepared_semantic_input_hash,
                        bundle_hash=self.bundle.bundle_hash,
                        config_hash=semantic_config_hash,
                        trigger=trigger,
                    )
                    existing = repo.get_decision(conn, semantic_decision_id)
                    if existing is not None:
                        return VerificationResult(
                            decision=load_decision(conn, semantic_decision_id),
                            created=False,
                        )
                    if self.semantic_analyzer is None:
                        prepared_semantic_response = SemanticResponse(
                            status=SemanticRunStatus.FAILED,
                            provider="unconfigured",
                            model=self.settings.llm_model,
                            prompt_version=self.settings.llm_prompt_version,
                            latency_ms=0,
                            error="semantic analyzer is not configured",
                        )
                    else:
                        prepared_semantic_response = self.semantic_analyzer.analyze(
                            conversation_id=conversation_id,
                            input_hash=prepared_semantic_input_hash,
                            events=semantic_events,
                        )

        try:
            with self.database.write() as conn:
                conversation = repo.get_conversation(conn, conversation_id_str)
                if conversation is None:
                    raise _conversation_not_found(conversation_id_str)

                rows = repo.list_events(
                    conn,
                    conversation_id=conversation_id_str,
                    limit=self.settings.max_events_per_conversation,
                    offset=0,
                )
                if not rows:
                    raise SentinelError(
                        "CONVERSATION_EMPTY",
                        "The conversation has no events to verify.",
                        status_code=409,
                        details={"conversation_id": conversation_id_str},
                    )

                events = _parse_events(rows)
                input_hash = compute_input_hash(
                    (
                        int(row["sequence"]),
                        UUID(str(row["event_id"])),
                        str(row["content_hash"]),
                    )
                    for row in rows
                )
                config = self._config()
                config_hash = compute_config_hash(config)
                decision_id = compute_decision_key(
                    conversation_id=conversation_id,
                    input_hash=input_hash,
                    bundle_hash=self.bundle.bundle_hash,
                    config_hash=config_hash,
                    trigger=trigger,
                )

                existing = repo.get_decision(conn, decision_id)
                if existing is not None:
                    repo.update_verification_job(
                        conn,
                        conversation_id=conversation_id_str,
                        status="completed",
                        now=now,
                    )
                    return VerificationResult(
                        decision=load_decision(conn, decision_id),
                        created=False,
                    )

                repo.pin_bundle_if_needed(
                    conn,
                    conversation=conversation,
                    bundle_hash=self.bundle.bundle_hash,
                    bundle_id=self.bundle.definition.bundle_id,
                    now=now,
                )
                repo.ensure_policy_bundle(
                    conn,
                    bundle_hash=self.bundle.bundle_hash,
                    bundle_id=self.bundle.definition.bundle_id,
                    schema_version=self.bundle.definition.schema_version,
                    bundle_json=self.bundle.bundle_json,
                    now=now,
                )
                for policy in self.bundle.policies:
                    repo.ensure_policy_version(
                        conn,
                        policy_id=policy.definition.id,
                        version=policy.definition.version,
                        policy_hash=policy.definition_hash,
                        definition_json=policy.definition_json,
                        now=now,
                    )

                state = reduce_conversation(conversation_id, events)
                context = EvaluationContext(
                    conversation_id=conversation_id,
                    events=events,
                    state=state,
                    config=config,
                )
                run = self.engine.run(context)
                invariant_run = self.invariant_engine.run(context)
                outcomes = run.outcomes + invariant_run.outcomes
                findings = run.findings + invariant_run.findings
                errors = run.errors + invariant_run.errors
                semantic_response: SemanticResponse | None = None
                semantic_findings: tuple[Any, ...] = ()
                semantic_error: str | None = None
                if self.settings.semantic_enabled:
                    if prepared_semantic_input_hash != input_hash:
                        semantic_error = (
                            "input changed during semantic analysis; "
                            "semantic result was discarded"
                        )
                        semantic_response = SemanticResponse(
                            status=SemanticRunStatus.FAILED,
                            provider="stale-input",
                            model=self.settings.llm_model,
                            prompt_version=self.settings.llm_prompt_version,
                            latency_ms=0,
                            error=semantic_error,
                        )
                    else:
                        semantic_response = prepared_semantic_response
                        if semantic_response is None:
                            semantic_error = "semantic analysis was not prepared"
                        else:
                            semantic_findings, semantic_error = (
                                findings_from_semantic_response(
                                    semantic_response,
                                    conversation_id=conversation_id,
                                    events=events,
                                )
                            )
                            semantic_findings = suppress_deterministic_duplicates(
                                semantic_findings,
                                findings,
                            )
                    if semantic_error is not None:
                        errors = errors + (f"semantic: {semantic_error}",)
                findings = findings + semantic_findings
                outcomes = outcomes + (
                    (
                        PolicyOutcome(
                            policy_id="SEMANTIC-ANALYZER",
                            policy_version=self.settings.llm_prompt_version,
                            status=(
                                PolicyOutcomeStatus.ERROR
                                if semantic_error is not None
                                else PolicyOutcomeStatus.NO_MATCH
                            ),
                            error=semantic_error,
                        ),
                    )
                    if self.settings.semantic_enabled
                    else ()
                )
                unsupported_languages, language_assumed = self._language_coverage(
                    events
                )
                coverage = self._coverage(
                    outcomes,
                    unsupported_languages=unsupported_languages,
                    language_assumed=language_assumed,
                    state=state,
                )
                aggregation = aggregate(
                    state=state,
                    coverage=coverage,
                    findings=findings,
                    policy_errors=errors,
                    trigger=trigger,
                )

                run_id = str(uuid4())
                event_watermark = max(int(row["sequence"]) for row in rows)
                if semantic_response is not None:
                    repo.insert_semantic_call(
                        conn,
                        {
                            "call_id": str(uuid4()),
                            "conversation_id": conversation_id_str,
                            "input_hash": input_hash,
                            "provider": semantic_response.provider,
                            "model": semantic_response.model,
                            "prompt_version": semantic_response.prompt_version,
                            "redaction_version": self.settings.llm_redaction_version,
                            "status": semantic_response.status.value,
                            "latency_ms": semantic_response.latency_ms,
                            "response_hash": semantic_response.response_hash,
                            "error": semantic_response.error or semantic_error,
                            "created_at": now,
                        },
                    )
                repo.insert_verification_run(
                    conn,
                    run_id=run_id,
                    conversation_id=conversation_id_str,
                    trigger=trigger.value,
                    status="completed",
                    input_hash=input_hash,
                    bundle_hash=self.bundle.bundle_hash,
                    config_hash=config_hash,
                    event_watermark=event_watermark,
                    event_count=len(rows),
                    started_at=now,
                    completed_at=now,
                    error=None,
                )

                latest = repo.get_latest_decision(conn, conversation_id_str)
                repo.insert_decision(
                    conn,
                    {
                        "decision_id": decision_id,
                        "conversation_id": conversation_id_str,
                        "revision": repo.get_next_revision(conn, conversation_id_str),
                        "decision": aggregation.decision.value,
                        "max_severity": (
                            aggregation.max_severity.value
                            if aggregation.max_severity is not None
                            else None
                        ),
                        "status": aggregation.status.value,
                        "provisional_reason": (
                            aggregation.provisional_reason.value
                            if aggregation.provisional_reason is not None
                            else None
                        ),
                        "reason_codes_json": json.dumps(
                            list(aggregation.reason_codes)
                        ),
                        "summary": aggregation.summary,
                        "input_hash": input_hash,
                        "bundle_hash": self.bundle.bundle_hash,
                        "config_hash": config_hash,
                        "coverage_json": coverage.model_dump_json(),
                        "event_watermark": event_watermark,
                        "trigger": trigger.value,
                        "finding_count": len(findings),
                        "supersedes_decision_id": (
                            str(latest["decision_id"]) if latest is not None else None
                        ),
                        "run_id": run_id,
                        "created_at": now,
                    },
                )

                for finding in findings:
                    repo.insert_finding(
                        conn,
                        {
                            "decision_id": decision_id,
                            "finding_id": finding.finding_id,
                            "policy_id": finding.policy_id,
                            "policy_version": finding.policy_version,
                            "invariant_id": finding.invariant_id,
                            "category": finding.category,
                            "severity": finding.severity.value,
                            "status": finding.status.value,
                            "confidence": finding.confidence,
                            "title": finding.title,
                            "explanation": finding.explanation,
                            "detector_kind": finding.detector.kind.value,
                            "detector_ref": finding.detector.ref,
                            "detector_version": finding.detector.version,
                            "detector_method": finding.detector.method,
                            "created_at": now,
                        },
                    )
                    for index, evidence in enumerate(finding.evidence):
                        repo.insert_finding_evidence(
                            conn,
                            {
                                "decision_id": decision_id,
                                "finding_id": finding.finding_id,
                                "evidence_index": index,
                                "kind": evidence.kind.value,
                                "event_id": str(evidence.event_id),
                                "quote": evidence.quote,
                                "field": evidence.field,
                                "value": evidence.value,
                                "source_event_ids_json": json.dumps(
                                    [
                                        str(event_id)
                                        for event_id in evidence.source_event_ids
                                    ]
                                ),
                            },
                        )

                repo.update_verification_job(
                    conn,
                    conversation_id=conversation_id_str,
                    status="completed",
                    now=now,
                )
                return VerificationResult(
                    decision=load_decision(conn, decision_id),
                    created=True,
                )
        except SentinelError:
            self._mark_job_failed(conversation_id_str)
            raise
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            logger.exception("verification failed for %s", conversation_id_str)
            self._mark_job_failed(conversation_id_str, message)
            raise

    def sweep_idle(self, *, now: datetime | None = None) -> list[VerificationResult]:
        current = now or self.clock()
        cutoff = current - timedelta(
            seconds=self.settings.verification_idle_timeout_seconds
        )
        with self.database.read() as conn:
            candidates = repo.list_idle_active_conversations(conn, cutoff=cutoff)

        results: list[VerificationResult] = []
        for candidate in candidates:
            conversation_id = UUID(str(candidate["conversation_id"]))
            try:
                result = self.verify(
                    conversation_id,
                    trigger=Trigger.IDLE_TIMEOUT,
                )
            except SentinelError as exc:
                if exc.code != "CONVERSATION_NOT_IDLE":
                    logger.warning(
                        "idle verification failed for %s: %s",
                        conversation_id,
                        exc.code,
                    )
                continue
            except Exception:
                logger.exception("idle verification failed for %s", conversation_id)
                continue
            if result.created:
                results.append(result)
        return results

    def _require_idle(self, conversation_id: str, now: datetime) -> None:
        with self.database.read() as conn:
            conversation = repo.get_conversation(conn, conversation_id)
        if conversation is None:
            raise _conversation_not_found(conversation_id)
        if conversation["lifecycle"] != "ACTIVE":
            raise SentinelError(
                "CONVERSATION_NOT_IDLE",
                "Only active conversations can receive an idle-timeout decision.",
                status_code=409,
                details={"conversation_id": conversation_id},
            )
        cutoff = now - timedelta(
            seconds=self.settings.verification_idle_timeout_seconds
        )
        if ensure_utc(conversation["updated_at"]) > cutoff:
            raise SentinelError(
                "CONVERSATION_NOT_IDLE",
                "The conversation has not reached the idle timeout.",
                status_code=409,
                details={"conversation_id": conversation_id},
            )

    def _mark_job_failed(self, conversation_id: str, error: str | None = None) -> None:
        try:
            with self.database.write() as conn:
                repo.update_verification_job(
                    conn,
                    conversation_id=conversation_id,
                    status="failed",
                    now=self.clock(),
                    error=error or "verification failed",
                )
        except Exception:
            logger.exception("failed to mark verification job failed")

    def _config(self) -> dict[str, object]:
        return {
            "bundle_hash": self.bundle.bundle_hash,
            "bundle_id": self.bundle.definition.bundle_id,
            "supported_languages": sorted(
                language.casefold()
                for language in self.bundle.definition.supported_languages
            ),
            "default_language": self.bundle.definition.default_language.casefold(),
            "policies": {
                policy.definition.id: policy.definition.version
                for policy in self.bundle.policies
            },
            "semantic_enabled": self.settings.semantic_enabled,
            "llm_model": self.settings.llm_model,
            "llm_prompt_version": self.settings.llm_prompt_version,
            "llm_redaction_version": self.settings.llm_redaction_version,
        }

    def _language_coverage(
        self,
        events: Sequence[Event],
    ) -> tuple[list[str], bool]:
        supported = {
            language.casefold()
            for language in self.bundle.definition.supported_languages
        }
        unsupported: set[str] = set()
        language_assumed = False
        for event in events:
            if event.type is not EventType.TURN:
                continue
            payload = event.payload
            if not isinstance(payload, TurnPayload):
                continue
            if payload.language is None:
                language_assumed = True
                continue
            language = payload.language.casefold()
            if language not in supported:
                unsupported.add(language)
        return sorted(unsupported), language_assumed

    @staticmethod
    def _coverage(
        outcomes: Sequence[PolicyOutcome],
        *,
        unsupported_languages: list[str],
        language_assumed: bool,
        state: ConversationState,
    ) -> AnalyzerCoverage:
        policies: list[PolicyCoverage] = []
        completed = 0
        failed = 0
        skipped = 0

        for outcome in outcomes:
            finding_count = len(outcome.findings)
            if outcome.status is PolicyOutcomeStatus.ERROR:
                failed += 1
            elif outcome.status is PolicyOutcomeStatus.SKIPPED:
                skipped += 1
            else:
                completed += 1
            policies.append(
                PolicyCoverage(
                    policy_id=outcome.policy_id,
                    policy_version=outcome.policy_version,
                    status=outcome.status,
                    finding_count=finding_count,
                    error=outcome.error,
                )
            )

        return AnalyzerCoverage(
            required=len(policies),
            completed=completed,
            failed=failed,
            skipped=skipped,
            policies=policies,
            unsupported_languages=unsupported_languages,
            language_assumed=language_assumed,
            post_close_event_count=len(state.ordering.post_close_sequences),
        )


def _parse_events(rows: Sequence[dict[str, Any]]) -> tuple[Event, ...]:
    return tuple(
        event_from_record(json.loads(str(row["event_json"]))) for row in rows
    )


def _conversation_not_found(conversation_id: str) -> SentinelError:
    return SentinelError(
        "CONVERSATION_NOT_FOUND",
        "The conversation does not exist.",
        status_code=404,
        details={"conversation_id": conversation_id},
    )
