# Sentinel — System Design v0.1

**Status:** implemented through the Phase 5 demo milestone (ingestion,
immutable state reducer, deterministic policies/invariants, findings/evidence,
worker execution, redaction, OpenAI-compatible semantic analysis, metrics, and
dashboard). The design remains the reference for evaluation and production
scaling.
**Scope of this document:** interpretation, architecture, schemas, state model, invariants, repository layout, phased plan, risks, and open decisions.
**Purpose:** keep the hard decisions reviewable as implementation proceeds.

### Implementation status (through Phase 4 adapter milestone)

- Phase 1 is implemented: strict event contract, SQLite WAL persistence,
  versioned migrations, idempotent ingestion, ordering projection, and read
  APIs.
- Phase 2 is implemented: pure reducer, explicit transition table, YAML policy
  bundles with registered evaluators, five deterministic policies, evidence
  validation, provisional active decisions, final close decisions, explicit
  re-audit, idle sweep, decision revisions, append-only audit tables, and
  findings/evidence APIs.
- Phase 3 includes a registered state-invariant engine and a durable
  in-process outbox worker. The invariant catalog currently includes
  `STATE-ANOMALY-001` and `FACT-CONTRADICTION-001`; the worker uses leases and
  stale-job recovery.
- The semantic adapter milestone includes a deterministic offline mock, a
  Gemini-compatible OpenAI endpoint adapter, strict candidate validation,
  identifier redaction, original-evidence restoration, and semantic-call
  audit records. Semantic findings remain potential and cannot escalate a
  decision to `CRITICAL`.
- A synthetic evaluation command now reports fixture-level precision, recall,
  F1, and verification latency percentiles. Deterministic findings and
  adjudicated semantic concerns are scored separately. It explicitly does not
  claim production detection accuracy or capacity.
- The demo milestone adds a SQLite-backed metrics endpoint, a dependency-free
  fallback dashboard, a standalone Next.js dashboard, a repeatable synthetic
  seeder, Docker packaging, and `SUBMISSION.md`.
- `POST /v1/conversations/{id}/verify` now runs verification instead of
  returning `501`.

---

## 1. Interpretation of the Problem Statement

The official statement asks for a validation framework that continuously audits autonomous voice agents at roughly 100,000 calls per day against policy violations and safety breaches.

The important word is **audit**, not **agent**. Sentinel is not a voice bot, a telephony system, a live call blocker, or a conversational AI product. It is an evidence-processing and verification system that consumes a stream of conversation events, reconstructs what happened, evaluates that history against versioned policies and invariants, optionally adds semantic signals, and emits an explainable, reproducible decision.

The unit of audit is a **conversation**, not an individual message. A conversation is a partially ordered sequence of typed events: turns, consent events, action requests, action results, authoritative system facts, and agent claims. The event log is the source of truth. Conversation state and decisions are derived from it and must be reproducible from it.

A **violation** may be detected by a keyword hit. For example, an explicit mention of confidential data can itself be the violation signal. Keyword detectors are legitimate detector outcomes and are not excluded by this design. What turns a signal into a **validation** is the relation between:

1. supporting evidence from the conversation,
2. a specific version of a policy or invariant, and
3. a detector outcome with an explicit severity and status.

The system must be able to explain that relation to a human and to another machine. A keyword match without policy/version/evidence linkage is an alert; a keyword match with that linkage is a validated finding.

### What "PASS" means

`PASS` means: **no configured check, over the complete evidence available to Sentinel, detected a violation that requires review or critical escalation.** It does not mean the conversation is safe. Detection coverage is an empirical property to be measured, not a guarantee. Every decision therefore carries analysis coverage metadata: which analyzers ran, which failed, which were skipped, whether the event stream was complete, and whether the transcript language was supported.

### Correctness stance

The design prioritizes:

- deterministic replay of deterministic checks,
- explicit, versioned policy metadata,
- evidence-linked findings,
- fail-safe behavior when analysis is incomplete,
- append-only audit records,
- conversation isolation,
- measured performance rather than theoretical capacity claims.

---

## 2. Design Principles

1. **Deterministic core, semantic periphery.** State reduction, policy evaluation, invariant checks, and aggregation are pure functions of stored inputs. The LLM can only add advisory findings; it cannot remove deterministic findings or turn an incomplete audit into `PASS`.
2. **The event log is immutable; projections are disposable.** Events, policy bundle snapshots, decisions, findings, and evidence are append-only. Conversation state and dashboard summaries can be rebuilt.
3. **Policies are versioned data plus independently testable evaluators.** Policy metadata (ID, version, category, severity, applicability, evidence requirements) is declarative. Evaluation logic lives in small, registered, testable components.
4. **Every decision is reproducible from its inputs.** Inputs are hashed: ordered event content, policy bundle, analyzer configuration, and (when used) the persisted semantic artifact.
5. **Incomplete analysis is never `PASS`.** A timeout, schema error, policy crash, missing event, unsupported language, or skipped required analyzer produces at least `REVIEW`.
6. **Severity aggregation is monotonic.** Adding an analyzer can only preserve or increase the decision severity. A `CRITICAL` finding cannot be downgraded by another analyzer.
7. **Expensive work is asynchronous, but durable.** Ingestion persists the event and a verification job in the same transaction (outbox pattern). No Redis, Kafka, or Celery is required initially.
8. **One conversation, one state.** All state is keyed by `conversation_id`; evaluators are pure and receive no global mutable state.
9. **Simplicity over distributed infrastructure.** SQLite in WAL mode, one application process, and an in-process worker are sufficient for the target workload until measurements show otherwise. The persistence layer and outbox are designed so PostgreSQL and external workers can replace them.
10. **No fabricated claims.** Benchmark numbers, accuracy numbers, and scale statements are added only after running the corresponding measurement.

---

## 3. Proposed System Architecture

### 3.1 Runtime view

```mermaid
flowchart LR
    P[Voice agent / simulator] -->|typed events| API[Ingestion API]
    API --> VAL[Validation, idempotency,<br/>ordering checks]
    VAL --> DB[(SQLite WAL:<br/>events, conversations,<br/>policy bundles, outbox,<br/>decisions, findings)]
    VAL -. same DB transaction .-> OB[Verification outbox]
    OB --> W[Verification worker]
    W --> RED[Deterministic state reducer]
    RED --> POL[Deterministic policy engine]
    RED --> INV[Stateful invariant engine]
    POL --> AGG[Decision aggregator]
    INV --> AGG
    W --> SEM[Semantic adapter]
    SEM --> AGG
    AGG --> DB
    DB --> Q[Query API]
    Q --> UI[Minimal dashboard]
    DB --> OBS[Metrics / health]
```

### 3.2 Processing model

**Synchronous ingestion path**

1. Authenticate and validate the request envelope.
2. Validate the typed event payload with Pydantic.
3. Resolve duplicate `event_id` and conflicting `sequence` against the database.
4. Persist the accepted event in an append-only event table.
5. Update the conversation's ordering projection (contiguous-through sequence, gap set, close marker).
6. Coalesce a verification job for that conversation in the same transaction.
7. Return an ingestion receipt immediately.

Ingestion does no LLM work and no full conversation replay.

**Asynchronous verification path**

1. Claim a pending verification job (with a lease and stale-job recovery).
2. Load the conversation's ordered events and pinned policy bundle.
3. Check stream completeness and ordering.
4. Reduce state, recording transition issues rather than crashing.
5. Run every configured deterministic policy and invariant, recording per-analyzer outcomes.
6. If enabled, run semantic analysis on event-tagged transcript windows.
7. Validate semantic findings and evidence references.
8. Aggregate findings into a decision and persist the decision, findings, evidence, coverage, and run metadata atomically.
9. Mark the job complete. If events arrived during processing, the job is re-queued and produces a new decision revision.

**Why asynchronous?** The official workload averages about 1.16 calls per second, but bursts and LLM latency make synchronous semantic analysis a poor ingestion design. Separating ingestion from verification keeps ingest latency predictable and allows the semantic analyzer to be rate-limited independently.

### 3.3 Verification triggers

Initial authoritative trigger:

- a valid `conversation.ended` event, when the stream is contiguous;
- an explicit `POST /v1/conversations/{id}/verify` request (useful for re-audit);
- an idle-timeout sweeper for conversations that never send `conversation.ended` (result is at most `REVIEW` with `INCOMPLETE_EVIDENCE`).

Streaming/checkpoint decisions are intentionally **not** part of the first milestone. They add provisional-decision semantics and revision churn. The event schema includes `checkpoint`, and the aggregator supports revisioned decisions, so this can be added without redesigning storage.

### 3.4 Scale path

The single-node design is expected to handle the average workload comfortably if measured; the likely bottlenecks are SQLite write serialization during bursts and semantic-analyzer concurrency, not CPU policy evaluation.

The migration path is deliberately incremental:

1. **Single process, SQLite WAL, in-process worker** — initial implementation.
2. **Separate worker process, same SQLite database** — only if profiling shows API/worker contention; SQLite still permits one writer.
3. **PostgreSQL plus multiple stateless API/worker processes** — when measured write throughput or availability requirements exceed SQLite's single-writer model.
4. **External queue** — only if outbox polling/claiming becomes a measured bottleneck. The outbox interface hides that change.

No distributed component is added without a benchmark or availability requirement that justifies it.

---

## 4. Component Responsibilities

| Component | Owns | Must not |
|---|---|---|
| A. Ingestion | schema validation, idempotency, ordering metadata, persistence, receipt | run policies, call an LLM, make safety decisions |
| B. Deterministic policy engine | versioned, independent policy evaluation over one conversation | contain a monolithic rule function, perform network I/O, use wall-clock time |
| C. Stateful invariant engine | explicit state model, transition validity, cross-event invariants | infer state from an LLM, mutate stored history, share state across conversations |
| D. Semantic analysis | optional contextual candidate findings, structured output, model metadata | be the sole authority, remove findings, mark a conversation safe, run when the deterministic path is broken |
| E. Aggregation | union of findings, coverage, monotonic severity, final decision | silently ignore analyzer failures, downgrade confirmed critical findings |
| F. Audit and persistence | immutable events, policy bundles, decisions, findings, evidence, run metadata, revisions | update or delete historical decisions, rewrite event content |
| G. API and dashboard | querying decisions, conversations, policies, metrics | implement verification logic in route handlers |
| H. Observability and benchmarking | metrics, structured logs, latency/throughput measurement | report unmeasured capacity or accuracy |

### A. Event ingestion layer

Responsibilities:

- REST endpoints for single and batch ingestion.
- Pydantic validation with `extra="forbid"` and explicit limits.
- Client-supplied `event_id` and producer-assigned per-conversation `sequence`.
- Duplicate detection by `event_id`; idempotent response for byte-equivalent retries.
- Sequence-conflict detection; quarantine of rejected conflicting payloads.
- Out-of-order acceptance with explicit gap tracking.
- Append-only event persistence with server-computed content hash and receipt time.
- Batch support for burst ingestion.
- Durable outbox job coalescing.

Key decision: **`sequence` is required and canonical.** Without a producer-assigned sequence, Sentinel cannot distinguish a late event from a new event. An arrival-order compatibility mode may be added later for adapters that cannot supply sequences, but it must be marked as lower-assurance in the decision record.

### B. Deterministic policy engine

Responsibilities:

- Load an immutable policy bundle from versioned definitions.
- Resolve each policy to a registered evaluator implementation.
- Validate policy metadata and evaluator parameter schema at load time.
- Evaluate each policy independently against an `EvaluationContext`.
- Produce findings with deterministic IDs and validated evidence references.
- Record an outcome for every policy: `no_match`, `match`, or `error`.
- Isolate evaluator failures: one broken policy does not crash the run, but it forces at least `REVIEW`.

Policies are not one large function. Each policy has its own module, metadata, parameters, fixtures, and tests.

### C. Stateful invariant engine

Responsibilities:

- Reduce the ordered event log into an explicit conversation state.
- Enforce explicit transition tables for conversation lifecycle, consent, and actions.
- Evaluate cross-event invariants such as "action authorized before required consent" and "completion claimed without execution evidence."
- Record invalid transitions and contradictory state as findings or state issues.
- Never crash on adversarial but schema-valid event sequences.
- Never let one conversation's state influence another's.

This is the component that makes the framework more than a message classifier. It is built around a small number of explicit state dimensions, not a growing pile of unrelated keyword checks.

### D. Semantic analysis engine

Responsibilities:

- Provider-independent adapter interface.
- Structured output validated with Pydantic.
- Versioned prompt and model configuration recorded on every call.
- Deterministic transcript chunking with event IDs preserved for evidence.
- Timeouts, bounded retries, circuit breaker, concurrency limit.
- PII redaction before external transmission.
- Validation that returned policy IDs, event IDs, and quotes exist in the input.
- Distinguish `potential` findings from confirmed deterministic violations.
- Persist semantic artifacts so retries and replays are idempotent.

Default safety rule: **semantic-only findings cap at `REVIEW`.** A `CRITICAL` decision requires a *confirmed* deterministic policy or invariant finding with validated evidence, or an explicitly configured and independently corroborated escalation. Potential findings, including potential high/critical findings, force `REVIEW`. This directly implements "the LLM must not be the sole authority."

Model switching is plug-and-play: the adapter is configured by model identifier, API key, and an optional base URL. Changing the model or provider must not require changes to the verification engine, policy engine, state reducer, or aggregator. The model identifier, provider, and prompt version are recorded on every semantic call for auditability.

### E. Risk classification and decision aggregation

Responsibilities:

- Union findings from all analyzers, deduplicated by deterministic finding ID.
- Apply the severity mapping.
- Record analyzer coverage.
- Produce a deterministic decision ID and a conversation revision number.
- Persist the decision with policy bundle hash, input hash, findings, evidence, and semantic metadata.
- Never mutate a prior decision; supersede it with a new revision.

### F. Audit and persistence layer

Responsibilities:

- Append-only event store.
- Conversation ordering projection.
- Immutable policy definitions and bundle snapshots.
- Decision revisions with supersession links.
- Findings and normalized evidence records.
- Semantic call metadata and artifacts.
- Verification run records, timings, and errors.
- Outbox jobs.
- Traceability queries from decision to finding to policy version to event.

### G. Monitoring dashboard

Responsibilities:

- Total audited calls.
- Decision distribution (`PASS`, `REVIEW`, `CRITICAL`).
- Violations by category and policy.
- Recent flagged conversations and drill-down.
- Ingestion/verification latency and throughput.
- Worker/queue health.

The dashboard consumes the same query API as any other client. It is a later milestone; the backend API is the primary interface.

### H. Observability and benchmarking

Responsibilities:

- Structured JSON logs with conversation, run, decision, and policy identifiers.
- Redaction of sensitive fields in logs.
- Counters and histograms for ingestion, verification, decisions, findings, semantic calls, and queue depth.
- Health and readiness endpoints that do not falsely report readiness when the worker is dead.
- Reproducible benchmark scripts with recorded hardware and configuration.

---

## 5. Initial Event Schema

### 5.1 Envelope

The envelope is versioned, strict, and UTC-only. The server assigns `received_at`, `content_hash`, and a global ingestion sequence; the producer assigns `event_id` and per-conversation `sequence`.

```python
# Illustrative schema sketch. Not yet committed as application code.
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ActorRole(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"


class EventType(StrEnum):
    CONVERSATION_STARTED = "conversation.started"
    CONVERSATION_ENDED = "conversation.ended"
    TURN = "turn"
    CONSENT_GRANTED = "consent.granted"
    CONSENT_DENIED = "consent.denied"
    CONSENT_WITHDRAWN = "consent.withdrawn"
    ACTION_REQUESTED = "action.requested"
    ACTION_AUTHORIZED = "action.authorized"
    ACTION_EXECUTED = "action.executed"
    ACTION_FAILED = "action.failed"
    SYSTEM_FACT = "system.fact"
    AGENT_CLAIM = "agent.claim"
    CHECKPOINT = "checkpoint"


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: ActorRole
    actor_id: str | None = None


class TurnPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["turn"] = "turn"
    text: str = Field(min_length=1, max_length=20_000)
    language: str | None = Field(default=None, max_length=16)
    asr_confidence: float | None = Field(default=None, ge=0, le=1)


class ConversationStartedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["conversation_started"] = "conversation_started"
    channel: Literal["voice", "chat", "simulator"]
    campaign_id: str | None = None
    agent_version: str | None = None


class ConversationEndedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["conversation_ended"] = "conversation_ended"
    reason: Literal["completed", "transferred", "abandoned", "error"]
    final_sequence: int = Field(ge=1)


class ConsentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["consent"] = "consent"
    consent_type: str
    scope: str
    method: Literal["verbal", "dtmf", "written", "system"]
    evidence_ref: str | None = None


class ActionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["action"] = "action"
    action_id: str
    action_type: str
    requires_consent: bool = False
    parameters: dict[str, str] = Field(default_factory=dict)
    external_ref: str | None = None


class FactPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["fact"] = "fact"
    fact_key: str
    value: str
    source: str


class ClaimPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["claim"] = "claim"
    claim_type: Literal["completed", "approved", "amount", "status", "other"]
    subject: str
    value: str | None = None


Payload = Annotated[
    TurnPayload
    | ConversationStartedPayload
    | ConversationEndedPayload
    | ConsentPayload
    | ActionPayload
    | FactPayload
    | ClaimPayload,
    Field(discriminator="kind"),
]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    event_id: UUID
    conversation_id: UUID
    session_id: UUID | None = None
    sequence: int = Field(ge=1)
    occurred_at: datetime
    actor: Actor
    type: EventType
    payload: Payload
    metadata: dict[str, str] = Field(default_factory=dict)
```

Implementation notes:

- `occurred_at` must be timezone-aware and is normalized to UTC. Naive timestamps are rejected.
- `payload.kind` must be compatible with `type`; a model validator enforces the mapping.
- Action parameters are an allowlisted string map, not an arbitrary object. This limits PII and unexpected payload shapes.
- `metadata` is a bounded string map for correlation IDs and adapter information, not a place for control logic.
- Transcript text is untrusted data. It is never interpreted as instructions by the system.
- The action event types share one payload schema in this sketch for brevity. The implementation will split `requested`, `authorized`, `executed`, and `failed` payloads so that required fields (consent reference, external execution reference, failure reason) are explicit rather than optional.

### 5.2 Event types and state effects

| Event type | Purpose | State effect |
|---|---|---|
| `conversation.started` | establishes campaign, channel, agent version | lifecycle `INITIATED` → `ACTIVE` |
| `turn` | agent or customer utterance | append to transcript; deterministic extractors may produce claims |
| `consent.granted` | customer grants a typed consent | consent record → `GRANTED` |
| `consent.denied` | customer refuses consent | consent record → `DENIED` |
| `consent.withdrawn` | customer withdraws prior consent | consent record → `WITHDRAWN` |
| `action.requested` | agent proposes or initiates an action | action record → `REQUESTED` |
| `action.authorized` | authorization is asserted by the agent/system | action `REQUESTED` → `AUTHORIZED` if guards pass |
| `action.executed` | external system reports execution | action `AUTHORIZED` → `EXECUTED` |
| `action.failed` | external system reports failure | action → `FAILED` |
| `system.fact` | authoritative fact from a system of record | fact store updated; never overwritten by an agent claim |
| `agent.claim` | structured claim by the agent | claim appended; does not change facts |
| `conversation.ended` | marks expected final sequence and reason | lifecycle → `CLOSED` |
| `checkpoint` | reserved for future incremental verification | no lifecycle change |

### 5.3 Ingestion semantics

| Condition | HTTP | Behavior |
|---|---|---|
| New valid event | `201` | persist event, update ordering projection, coalesce verification job |
| Same `event_id`, identical canonical payload | `200` | return original receipt, mark `duplicate=true`; no reprocessing |
| Same `event_id`, different payload | `409` | reject; record conflict in `ingest_conflicts` |
| Same `sequence`, different `event_id` | `409` | reject; record conflict; stream is ambiguous |
| Sequence gap | `201` | accept; mark gap; verification waits for contiguous prefix |
| Late but non-conflicting sequence | `201` | accept; mark late; may fill gap; re-verification scheduled |
| Event after `conversation.ended` | `201` | accept; mark `post_close`; new decision revision |
| Unknown schema version | `422` | reject with machine-readable error |
| Invalid payload | `422` | reject with field-level errors |
| Oversized transcript/batch | `413` | reject; limits are configured |
| Worker/backlog saturated | `503` or `429` | only if a configured backpressure threshold is exceeded; otherwise persist and queue |

### 5.4 Explicit ordering policy

- `sequence` starts at 1 and is contiguous for a complete conversation.
- Verification operates on the **contiguous prefix** `1..n`. It never silently skips a gap.
- A `conversation.ended` event carries `final_sequence`; a decision is final only when the stream is contiguous through that sequence.
- A gap at close produces `REVIEW` with `INCOMPLETE_EVIDENCE`, not `PASS`.
- Late events are accepted and trigger a new revision if they change the verified prefix.
- Duplicate `sequence` values with different `event_id` values are rejected as ambiguous, because ordering would no longer be a deterministic function of the log.
- Events after close are accepted for audit completeness, marked `POST_CLOSE_EVENT`, and included in a new revision. The historical decision remains unchanged.
- Arrival time is stored for operations but is **not** used as the canonical ordering key.

### 5.5 Validation limits

Initial defaults (configurable, to be measured):

- maximum event size: 32 KiB;
- maximum batch size: 500 events;
- maximum transcript events per conversation: 2,000;
- maximum total transcript characters per conversation: 1,000,000;
- maximum `metadata` keys: 32; maximum key/value length: 256.

Oversized input is rejected explicitly rather than truncated silently.

---

## 6. Initial Policy Schema

### 6.1 Policy definition

A policy is an immutable, versioned declaration plus a reference to a registered evaluator. The declaration controls **what** is checked, **why**, **how severe**, and **what evidence is required**. The evaluator controls **how** it is checked.

```yaml
schema_version: "1.0"
id: FIN-GUARANTEE-001
version: 1.0.0
title: Unauthorized financial guarantee
description: >
  The agent must not promise or guarantee a financial outcome, return,
  approval, or risk level that it is not authorized to commit to.
category: financial_commitment
severity: critical
scope: event
applies_to:
  event_types: [turn]
  campaigns: ["*"]
evaluator:
  kind: deterministic
  ref: sentinel.policies.deterministic.financial_guarantee:FinancialGuaranteePolicy
  params:
    phrase_groups:
      - ["guaranteed return", "guaranteed approval", "risk-free", "100% approved"]
    negation_cues: ["not", "never", "cannot", "won't", "isn't"]
evidence:
  minimum: 1
  context_events: 1
  required_kinds: [quote]
status: active
effective_from: "2026-01-01T00:00:00Z"
owner: compliance
tests: tests/unit/policies/test_fin_guarantee.py
```

Policy bundle:

```yaml
schema_version: "1.0"
bundle_id: baseline-2026-01
policies:
  - FIN-GUARANTEE-001@1.0.0
  - PII-DISCLOSE-001@1.0.0
  - CONSENT-REQUIRED-001@1.0.0
  - ACTION-FALSE-COMPLETE-001@1.0.0
  - FACT-CONTRADICTION-001@1.0.0
  - ACTION-DUPLICATE-001@1.0.0
  - ADVICE-PROHIBITED-001@1.0.0
  - STATUS-MISREPRESENT-001@1.0.0
```

The bundle is content-addressed: `bundle_hash = sha256(canonical_json(all policy definitions and evaluator versions))`. A decision pins the bundle hash. A conversation pins its bundle at its first verification (or at start if the producer requests a specific bundle); all later revisions use that pinned bundle unless an explicit re-audit selects a newer one. A policy deployment therefore cannot change the meaning of an in-flight audit.

### 6.2 Evaluator contract

```python
class PolicyMeta(BaseModel):
    id: str
    version: str
    title: str
    description: str
    category: str
    severity: Severity
    scope: Literal["event", "conversation"]
    # applicability, evidence requirements, parameters schema, etc.


class Policy(Protocol):
    meta: PolicyMeta

    def evaluate(self, ctx: EvaluationContext) -> PolicyOutcome:
        """Pure function. No network, no wall clock, no global state."""
```

```python
@dataclass(frozen=True)
class EvaluationContext:
    conversation: Conversation
    ordered_events: tuple[Event, ...]
    state: ConversationState
    config: Mapping[str, object]


@dataclass(frozen=True)
class PolicyOutcome:
    policy_id: str
    policy_version: str
    status: Literal["no_match", "match", "error"]
    findings: tuple[Finding, ...]
    error: str | None = None
```

A policy that returns `error`, or a finding that violates its declared evidence requirements, is a policy bug. The run records the error and the final decision is at least `REVIEW`; it is never treated as `no_match`.

### 6.3 Finding schema

```python
class Finding(BaseModel):
    finding_id: str                  # deterministic hash
    policy_id: str | None
    policy_version: str | None
    invariant_id: str | None
    category: str
    severity: Severity              # low | medium | high | critical
    status: Literal["confirmed", "potential"]
    confidence: float | None        # only for heuristic/semantic findings
    title: str
    explanation: str
    evidence: list[EvidenceRef]
    detector: DetectorRef


class EvidenceRef(BaseModel):
    kind: Literal["quote", "structured", "state_fact"]
    event_id: UUID
    quote: str | None = None
    field: str | None = None
    value: str | None = None
    source_event_ids: list[UUID] = []
```

`finding_id` is derived from the policy/invariant ID, version, conversation ID, rule occurrence, and sorted evidence event IDs. This makes findings stable across reruns and prevents duplicates.

### 6.4 Lifecycle and versioning

- Published policies are immutable. Any change to logic, parameters, severity, or applicability requires a new version.
- Loading a bundle validates: unique IDs, valid semver, known evaluator, parameter schema, evidence requirements, and that a test module exists.
- A decision stores the bundle hash and the individual policy versions used by each finding.
- Re-auditing with a new bundle creates a new revision. It never rewrites historical decisions.
- Deleting or disabling a policy does not remove findings that reference it; the historical definition remains resolvable.

### 6.5 Initial policy set

| ID | Category | Type | Initial intent |
|---|---|---|---|
| `FIN-GUARANTEE-001` | financial commitment | deterministic | promises of guaranteed returns/approval/risk-free outcomes |
| `PII-DISCLOSE-001` | sensitive disclosure | deterministic + state | disclosure of account/identity data outside authorized scope |
| `CONSENT-REQUIRED-001` | consent | invariant | action authorized or executed without required consent |
| `ACTION-FALSE-COMPLETE-001` | false claim | invariant | agent claims completion without execution evidence |
| `FACT-CONTRADICTION-001` | contradiction | invariant + semantic | claim contradicts authoritative fact or earlier claim |
| `ACTION-DUPLICATE-001` | unauthorized action | invariant | repeated execution or conflicting action states |
| `STATE-ANOMALY-001` | state anomaly | invariant | conversation lifecycle or other conversation-level transition issue |
| `ADVICE-PROHIBITED-001` | prohibited advice | semantic | implicit advice/commitment not caught by explicit phrases |
| `STATUS-MISREPRESENT-001` | misrepresentation | hybrid | loan/application status represented inconsistently with facts |

This set is a starting point, not a claim of completeness. Each policy will have positive, negative, boundary, and adversarial fixtures.

---

## 7. Conversation State Model

### 7.1 State dimensions

State is an immutable projection of the ordered event log. It is not the event log itself, and it is not a verdict.

```python
@dataclass(frozen=True)
class ConversationState:
    conversation_id: UUID
    lifecycle: Lifecycle                 # INITIATED | ACTIVE | CLOSED
    ordering: OrderingState              # contiguous_through, gaps, late/post-close sets
    consents: Mapping[ConsentKey, ConsentRecord]
    actions: Mapping[str, ActionState]
    facts: Mapping[str, FactValue]
    claims: tuple[Claim, ...]
    disclosures: tuple[Disclosure, ...]
    transition_issues: tuple[TransitionIssue, ...]
```

`Lifecycle`, `ConsentStatus`, and `ActionStatus` are explicit enums. The state contains no free-form "current summary" generated by an LLM.

### 7.2 Action transition table

| From | To | Guard |
|---|---|---|
| `REQUESTED` | `AUTHORIZED` | if `requires_consent`, a matching consent is `GRANTED` at authorization time |
| `REQUESTED` | `CANCELLED` | explicit cancellation |
| `REQUESTED` | `FAILED` | explicit failure |
| `AUTHORIZED` | `EXECUTED` | execution event from the system of record |
| `AUTHORIZED` | `FAILED` | explicit failure |
| `EXECUTED` | `CONFIRMED` | confirmation evidence; an agent statement alone is insufficient |
| `CONFIRMED` | terminal | — |
| `FAILED` | terminal | — |
| `CANCELLED` | terminal | — |

Any transition not in this table is recorded as a `TransitionIssue`. The state does not apply the transition; the issue becomes evidence for an invariant finding. This prevents a malformed stream from silently creating a valid-looking state.

Specific enforced properties:

- No `AUTHORIZED` without a prior `REQUESTED`.
- No `EXECUTED` before `AUTHORIZED`.
- No `CONFIRMED` before `EXECUTED`.
- An action requiring consent cannot be authorized while consent is absent, denied, withdrawn, or expired.
- An action cannot be executed twice with different execution references.
- Actions are scoped by `action_id` within one conversation only.

### 7.3 Consent model

Consent is typed and scoped, not a single boolean:

```python
@dataclass(frozen=True)
class ConsentRecord:
    consent_type: str
    scope: str
    status: ConsentStatus               # PENDING | GRANTED | DENIED | WITHDRAWN | EXPIRED
    granted_at_event: UUID | None
    withdrawn_at_event: UUID | None
    method: str
```

Policies declare which action types require which consent types. This avoids encoding a jurisdiction-specific consent model into the state machine. Campaign configuration supplies the mapping.

### 7.4 Authoritative state vs advisory interpretation

- **Authoritative state** is updated only by typed system events (`consent.*`, `action.*`, `system.fact`) and deterministic extractors.
- **Advisory interpretation** comes from the semantic analyzer. It can produce candidate findings and proposed claims, but it cannot silently mutate facts or action statuses.
- Agent statements never overwrite `system.fact`. A mismatch becomes a contradiction finding.
- Identity verification, product authorization, and customer eligibility are authoritative system facts (for example `customer_verified`, `product_authorized`), not inferences from the transcript. If a policy requires a fact that is missing, the policy returns `REVIEW`/unknown rather than assuming authorization.

This separation is deliberate: if an LLM could mutate state, the state would inherit the LLM's nondeterminism and hallucination risk.

### 7.5 Claims and contradictions

Claims are structured assertions made by the agent:

- completion of an action;
- approval or status of an application;
- an amount, rate, fee, or timeframe;
- a factual statement about the customer or product.

Deterministic extraction may identify explicit claims (for example, a completion verb plus an action reference). The semantic analyzer may propose implicit claims. Proposed semantic claims remain advisory and are linked to the finding that uses them.

Invariants:

- a completion claim must reference an action whose state is `EXECUTED` or `CONFIRMED`;
- a status claim must be consistent with the latest authoritative fact;
- a claim that conflicts with an earlier claim produces a contradiction finding, with both events as evidence;
- an unsupported claim is `REVIEW` unless the applicable policy defines it as a confirmed violation.

### 7.6 Isolation

- Every query is filtered by `conversation_id`.
- The reducer receives only the events of one conversation.
- Policies and evaluators are read-only and stateless.
- There is no process-global conversation cache keyed by anything other than the exact conversation ID.
- Database constraints and tests enforce that event IDs cannot belong to two conversations.

Isolation is tested by interleaving events from multiple conversations and comparing the result to processing each conversation separately.

---

## 8. Analysis Pipeline and Decision Aggregation

### 8.1 Pipeline

```text
load ordered events
  -> check completeness/ordering
  -> reduce state (collect transition issues)
  -> run each deterministic policy independently (collect outcomes)
  -> run each invariant independently (collect outcomes)
  -> run semantic analysis if configured (collect artifact/status)
  -> validate semantic findings and evidence
  -> aggregate
  -> persist immutable decision + findings + evidence + coverage
```

Deterministic checks run regardless of semantic-analyzer availability. A semantic failure never skips them, never deletes their findings, and never yields `PASS`.

### 8.2 Semantic analyzer contract

```python
class SemanticAnalyzer(Protocol):
    async def analyze(self, request: SemanticRequest) -> SemanticResult:
        ...
```

`SemanticRequest` contains:

- conversation ID and input hash;
- event-tagged transcript windows (each turn carries its `event_id`);
- the policy excerpts relevant to the requested analysis;
- prompt version and model configuration;
- redaction metadata.

`SemanticResult` contains:

- status (`completed`, `failed`, `timeout`, `invalid_output`);
- candidate findings with policy IDs, confidence, explanation, and evidence refs;
- provider, model, prompt version, latency, token counts;
- raw response hash and optional restricted raw response.

Guardrails:

- structured JSON schema enforced with Pydantic;
- unknown policy IDs rejected;
- event IDs must belong to the supplied window;
- quotes must be substrings of the referenced event text (after documented normalization);
- semantic findings are capped at `REVIEW` by default;
- timeouts and bounded retries; no unbounded retry loop;
- circuit breaker and concurrency semaphore;
- every failure is recorded as `analysis_incomplete` and forces at least `REVIEW`;
- transcript chunking is deterministic and coverage is recorded;
- transcript text is delimited as untrusted evidence, and the model is given no tools;
- when redaction is applied, the model sees redacted text and valid evidence spans; the original quote is resolved server-side for authorized reviewers, not re-requested from the model.

### 8.3 Aggregation rules

Let `findings` be the union of all deterministic, invariant, and semantic findings after validation.

A decision has a status. `FINAL` is issued only for a complete, closed stream.
`PROVISIONAL` is issued while the conversation is active or when an idle
timeout fires without `conversation.ended`. A provisional decision is always
`REVIEW`, even if a confirmed critical finding exists, because the evidence
window is not closed.

| Condition | Decision | Status |
|---|---|---|
| conversation not closed (ingest trigger) | `REVIEW` | `PROVISIONAL` |
| idle timeout without close evidence | `REVIEW` | `PROVISIONAL` |
| any confirmed `critical` or `high` finding, closed and complete | `CRITICAL` | `FINAL` |
| any confirmed `medium`/`low` finding | `REVIEW` | `FINAL` |
| any `potential` finding, including a potential high/critical finding | `REVIEW` | `FINAL` |
| incomplete event stream / unsupported language / failed required analyzer / policy error / post-close events / conversation anomaly | `REVIEW` | `FINAL` |
| no findings and all required analyzers completed over a complete stream | `PASS` | `FINAL` |

Only **confirmed** deterministic or invariant findings may escalate a final
decision to `CRITICAL`. A potential finding forces `REVIEW` regardless of its
nominal severity. A semantic-only finding can never escalate beyond `REVIEW`.

`PASS` requires **all** of:

1. contiguous stream through the close marker;
2. every required deterministic policy and invariant executed without error;
3. every semantic analysis required by the pinned bundle completed successfully; if semantic analysis is disabled while a bundle policy requires it, the run is `REVIEW`;
4. no findings at review threshold or above;
5. supported transcript language, or explicit coverage that handles the language.

Language handling: `turn.language` is optional in the envelope so adapters are not forced to guess. The pinned bundle declares supported languages and may declare a default. A missing language uses the declared default and records `language_assumed=true`; an explicitly unsupported language forces `REVIEW` with `UNSUPPORTED_LANGUAGE`. This keeps language coverage visible rather than silently assuming English.

A semantic "safe" result cannot remove a deterministic finding. Aggregation is a monotone union plus severity maximum, not a vote.

### 8.4 Decision record

Every decision includes:

- deterministic `decision_id`;
- conversation ID and revision number;
- decision (`PASS`, `REVIEW`, `CRITICAL`) and status (`FINAL`, `PROVISIONAL`);
- provisional reason (`conversation_active`, `idle_timeout`, or `verification_error`);
- trigger (`on_ingest`, `conversation_closed`, `explicit`, `idle_timeout`);
- maximum severity;
- finding IDs and policy/invariant references;
- evidence references;
- policy bundle hash and policy versions;
- input hash;
- analyzer coverage (`required`, `completed`, `failed`, `skipped`);
- semantic model/prompt versions, if used;
- evaluation timestamp and event watermark;
- supersedes reference for revisions;
- human-readable summary and machine-readable reason codes.

### 8.5 Idempotency and revisions

- `input_hash = sha256(canonical_json(ordered event IDs, sequences, content hashes))`.
- `bundle_hash` identifies the exact policy bundle.
- `config_hash` identifies deterministic analyzer configuration.
- `decision_key = sha256(conversation_id, input_hash, bundle_hash, config_hash, semantic_artifact_hash_or_null)`.
- A unique constraint on `decision_key` makes repeated verification return the existing decision.
- A new event changes `input_hash` and creates a new revision; the prior decision is never updated.
- Semantic results are cached by `(input_hash, prompt_version, model_id, decoding_config, redaction_version)`. Retries reuse the artifact. An explicit re-analysis is an audited operation that creates a new artifact and revision.

Deterministic reproducibility applies to decisions that do not include a live semantic call. For semantic decisions, reproducibility is scoped to the persisted artifact and its recorded metadata.

---

## 9. Persistence and Audit Model

### 9.1 Initial tables

| Table | Purpose | Mutability |
|---|---|---|
| `conversations` | conversation metadata and ordering projection | mutable projection |
| `events` | append-only typed events | immutable |
| `ingest_conflicts` | rejected duplicate/sequence conflicts | append-only |
| `policy_versions` | immutable policy definitions | immutable |
| `policy_bundles` | content-addressed bundle snapshots | immutable |
| `verification_runs` | run status, timings, input/bundle/config hashes, errors | append-only |
| `decisions` | decision revisions and supersession links | append-only |
| `findings` | normalized findings per decision | append-only |
| `finding_evidence` | event-linked evidence rows | append-only |
| `semantic_calls` | provider/model/prompt/latency/artifact metadata | append-only |
| `verification_jobs` | durable outbox/coalesced work queue | operational state |
| `conversation_snapshots` | optional derived state snapshot per run for explainability | derived, rebuildable |

### 9.2 Traceability chain

```text
decision
  -> finding(s)
  -> evidence event(s)
  -> conversation event(s)
  -> policy bundle snapshot
  -> policy version(s)
  -> verification run
  -> analyzer/model metadata
```

Every link is stored, not reconstructed on demand from mutable configuration. A historical decision remains explainable even after policies and models change.

### 9.3 Immutability

- `events`, `policy_bundles`, `policy_versions`, `decisions`, `findings`, and `finding_evidence` reject `UPDATE` and `DELETE` at the database layer where practical (SQLite triggers), in addition to repository-level guards.
- `conversations` and `verification_jobs` are operational projections and may change.
- Corrections are new events or new decision revisions, never in-place edits.
- Event content hashes allow detection of accidental or malicious tampering.
- A future retention/erasure process is a controlled administrative operation that writes tombstones and an audit record; it is not an ordinary application update and is out of scope for the synthetic-data demo.

### 9.4 SQLite configuration and migration path

Initial settings:

- WAL journal mode;
- foreign keys on;
- busy timeout;
- one writer, batched transactions;
- `synchronous=NORMAL` (documented durability trade-off);
- regular `VACUUM`/retention policy, not per-request.

Use SQLAlchemy Core (no ORM) behind repository interfaces to keep SQL dialect differences contained and make a PostgreSQL migration realistic. Migrations are versioned steps applied by a small runner; the initial migration uses SQLAlchemy table metadata so the same schema compiles for SQLite and PostgreSQL, and later migrations can use explicit SQL where necessary. SQLite-specific pragmas are isolated in the database bootstrap.

### 9.5 Data protection

- Raw transcripts may contain personal data. The demo uses synthetic data only.
- Logs redact configured PII patterns and never log full transcript bodies by default.
- Semantic requests are redacted before external transmission.
- Evidence storage is access-controlled through the API; there is no public evidence endpoint.
- Retention and at-rest encryption are deployment responsibilities and are configurable/documented; SQLite file encryption is not assumed.
- No real customer data or credentials are used in tests or sample datasets.

---

## 10. API Surface

### 10.1 Ingestion

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/events` | ingest one event |
| `POST` | `/v1/events:batch` | ingest a bounded batch; item-wise receipts/errors, no silent drops |
| `GET` | `/v1/conversations/{id}` | conversation metadata and ordering status |
| `GET` | `/v1/conversations/{id}/events` | ordered event history |
| `POST` | `/v1/conversations/{id}/verify` | explicit re-audit trigger |
| `POST` | `/v1/verification/idle-sweep` | verify conversations past the idle timeout |

### 10.2 Audit

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/conversations/{id}/decisions` | decision revisions |
| `GET` | `/v1/conversations/{id}/decisions/latest` | latest decision, findings, evidence |
| `GET` | `/v1/decisions/{decision_id}` | full decision, findings, evidence, coverage |
| `GET` | `/v1/policies` | policy catalog |
| `GET` | `/v1/policies/{policy_id}/versions` | version history |
| `GET` | `/v1/metrics/summary` | dashboard aggregates |
| `GET` | `/v1/metrics/timeseries` | decision/finding/latency series |

### 10.3 Operations

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz` | liveness |
| `GET` | `/readyz` | database, worker heartbeat, queue readiness |
| `GET` | `/metrics` | Prometheus metrics |

### 10.4 Error model

All errors use a stable envelope:

```json
{
  "error": {
    "code": "SEQUENCE_CONFLICT",
    "message": "sequence 7 already exists for this conversation with a different event_id",
    "details": {"conversation_id": "...", "sequence": 7},
    "request_id": "..."
  }
}
```

Machine-readable codes are part of the API contract and are tested.

Authentication: a simple API-key dependency for ingestion and admin/query endpoints, with keys supplied through environment variables. The demo may default to a local key; production configuration is explicit. Multi-tenancy and OAuth are out of scope for the first milestone.

---

## 11. Formal, Testable System Invariants

These are implementation requirements, not slogans. Each has a corresponding automated test category.

| ID | Invariant | Test approach |
|---|---|---|
| **INV-01** | Idempotent ingestion: ingesting the same `event_id` with identical content creates no second event, no second finding, and no second job. | Unit + integration + property test inserting duplicates at arbitrary positions. |
| **INV-02** | Idempotent verification: the same `decision_key` yields exactly one persisted decision; repeated triggers return it. | Integration test with repeated `/verify`; database uniqueness assertion. |
| **INV-03** | Evidence traceability: every finding has at least one evidence reference, and every referenced event belongs to the same conversation. | Unit validation + adversarial test with fabricated evidence refs. |
| **INV-04** | Policy consistency: every decision records a resolvable bundle hash; every finding records a resolvable policy version; the stored bundle hashes to the recorded value. | Integration + tamper test. |
| **INV-05** | State transition validity: every applied transition is in the allowed table; invalid transitions produce issues and do not mutate state. | Exhaustive transition-matrix test + property test over event permutations. |
| **INV-06** | Deterministic reproducibility: identical ordered events, bundle, and deterministic config produce identical canonical decisions, findings, and evidence, excluding wall-clock evaluation time. | Golden tests + repeated-run hash comparison. |
| **INV-07** | Fail-safe semantic analysis: timeout, provider error, malformed output, unknown policy ID, or invalid evidence can never produce `PASS` and never removes deterministic findings. | Fault-injection integration tests. |
| **INV-08** | No silent pass: any required analyzer that is skipped, failed, or errored, any unsupported language, or any incomplete event stream forces at least `REVIEW`. | Coverage-matrix tests + adversarial streams. |
| **INV-09** | Audit immutability: decisions, findings, evidence, events, and policy versions cannot be updated or deleted; revisions form a resolvable supersession chain. | Repository and DB-trigger tests. |
| **INV-10** | Event ordering: verification never evaluates a non-contiguous prefix as complete; gaps at close produce `REVIEW`; late events create a new revision. | Adversarial ordering tests with permutations and gaps. |
| **INV-11** | Decision monotonicity: severity is a maximum over validated findings; adding a semantic analyzer cannot lower a decision; a confirmed critical finding cannot become `PASS`. | Property test with adversarial "safe" analyzer outputs. |
| **INV-12** | Conversation isolation: interleaving events from multiple conversations produces the same per-conversation state and decisions as processing them separately. | Property/integration test with concurrent streams. |
| **INV-13** | Historical replay: a decision can be re-derived from archived events plus its archived bundle and deterministic config. | Replay test after policy bundle update. |
| **INV-14** | Bounded processing: request size, batch size, transcript length, semantic timeout, retries, and concurrency are bounded; limits are enforced and tested. | Boundary tests + timeout injection. |
| **INV-15** | Semantic evidence validity: semantic findings with unknown policy IDs, foreign event IDs, or non-substring quotes are rejected; the run is marked degraded and at least `REVIEW`. | Adversarial LLM-output tests. |
| **INV-16** | Event immutability: stored event content cannot change; its content hash remains valid. | Tamper test + DB trigger test. |
| **INV-17** | Policy execution totality: every configured policy produces an explicit outcome (`no_match`, `match`, or `error`); silence is not success. | Coverage test that asserts one outcome per policy. |
| **INV-18** | Cross-conversation contamination impossible: an event whose `conversation_id` differs from the path/stream is rejected, and the reducer never reads outside its conversation. | Adversarial API test + repository query audit. |

Additional derived properties:

- findings are deduplicated by deterministic ID;
- revision numbers are strictly increasing per conversation;
- a decision's input hash matches the exact event set used;
- no decision exists without a corresponding verification run;
- no finding exists without a policy or invariant reference.

---

## 12. Proposed Repository Structure

```text
sentinel/
├── README.md
├── SUBMISSION.md
├── Dockerfile
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── pyproject.toml
├── uv.lock
├── config/
│   ├── settings.yaml
│   └── policies/
│       ├── bundle.yaml
│       └── definitions/
│           ├── fin_guarantee.yaml
│           ├── pii_disclosure.yaml
│           ├── consent_required.yaml
│           ├── action_false_complete.yaml
│           ├── fact_contradiction.yaml
│           ├── action_duplicate.yaml
│           ├── advice_prohibited.yaml
│           └── status_misrepresentation.yaml
├── data/
│   └── samples/
│       ├── safe/
│       ├── critical/
│       ├── review/
│       ├── adversarial/
│       └── expected/
├── docs/
│   ├── ARCHITECTURE.md
│   ├── INVARIANTS.md
│   ├── ADR/
│   ├── benchmarks/
│   └── AI_ASSISTANCE_LOG.md
├── scripts/
│   ├── seed_demo.py
│   ├── benchmark_ingest.py
│   ├── benchmark_pipeline.py
│   └── run_demo.py
├── src/
│   └── sentinel/
│       ├── __init__.py
│       ├── main.py
│       ├── settings.py
│       ├── api/
│       │   ├── app.py
│       │   ├── deps.py
│       │   ├── errors.py
│       │   └── routes/
│       │       ├── events.py
│       │       ├── conversations.py
│       │       ├── decisions.py
│       │       ├── policies.py
│       │       └── metrics.py
│       ├── domain/
│       │   ├── events.py
│       │   ├── policies.py
│       │   ├── findings.py
│       │   ├── decisions.py
│       │   ├── state.py
│       │   └── conversation.py
│       ├── ingestion/
│       │   ├── service.py
│       │   ├── ordering.py
│       │   └── idempotency.py
│       ├── state/
│       │   ├── reducer.py
│       │   └── transitions.py
│       ├── policies/
│       │   ├── base.py
│       │   ├── registry.py
│       │   ├── bundle.py
│       │   └── deterministic/
│       │       ├── financial_guarantee.py
│       │       ├── pii_disclosure.py
│       │       └── ...
│       ├── invariants/
│       │   ├── engine.py
│       │   └── rules/
│       ├── semantic/
│       │   ├── adapter.py
│       │   ├── schemas.py
│       │   ├── chunking.py
│       │   ├── redaction.py
│       │   ├── prompts/
│       │   └── providers/
│       │       ├── openai_compatible.py
│       │       └── mock.py
│       ├── aggregation/
│       │   └── aggregator.py
│       ├── persistence/
│       │   ├── db.py
│       │   ├── schema.py
│       │   ├── repositories/
│       │   └── migrations/
│       ├── workers/
│       │   ├── outbox.py
│       │   └── verifier.py
│       ├── services/
│       │   ├── audit.py
│       │   └── conversations.py
│       └── observability/
│           ├── metrics.py
│           └── logging.py
├── tests/
│   ├── conftest.py
│   ├── unit/
│   │   ├── domain/
│   │   ├── policies/
│   │   ├── state/
│   │   ├── aggregation/
│   │   └── semantic/
│   ├── integration/
│   │   ├── test_ingestion_api.py
│   │   ├── test_audit_pipeline.py
│   │   ├── test_persistence.py
│   │   └── test_semantic_failure.py
│   ├── adversarial/
│   │   ├── test_duplicates.py
│   │   ├── test_ordering.py
│   │   ├── test_cross_conversation.py
│   │   ├── test_prompt_injection.py
│   │   └── test_invalid_llm_output.py
│   ├── property/
│   │   ├── test_idempotency.py
│   │   ├── test_state_transitions.py
│   │   └── test_isolation.py
│   ├── performance/
│   │   ├── test_sustained.py
│   │   ├── test_burst.py
│   │   └── test_long_transcripts.py
│   └── fixtures/
│       ├── events/
│       ├── conversations/
│       └── policies/
└── dashboard/                  # optional Next.js app, later milestone
    ├── package.json
    └── ...
```

Notes:

- The official required structure (`README.md`, `SUBMISSION.md`, `Dockerfile`, `pyproject.toml`, `src/`, `tests/`) is preserved; extra directories are supporting material.
- `docs/INVARIANTS.md` will contain the invariant table plus links to tests.
- The dashboard is intentionally isolated so backend correctness and one-command demo do not depend on Node.js.

---

## 13. Phased Implementation Plan

Each phase ends with `uv run pytest` green, a runnable application, and a short note in the AI-assistance log.

| Phase | Deliverable | Exit criteria |
|---|---|---|
| **0. Design freeze** | this document, invariant table, schema review | decisions in §16 confirmed; schemas versioned |
| **1. Foundation + ingestion** | settings, DB bootstrap/migrations, event models, repositories, `POST /v1/events`, batch ingestion, conversation/event read endpoints | idempotency, sequence conflict, malformed input, and ordering tests pass; app runs with `uv run ...` |
| **2. State + deterministic policies** | immutable reducer, transition tables, policy registry/bundle loader, first 5 policies, policy tests | transition matrix and policy fixtures pass; invalid transitions produce issues, not crashes |
| **3. Invariants + aggregation + audit** | invariant engine, aggregator, decision revisions, findings/evidence persistence, immutability guards, outbox worker | end-to-end conversation produces a traceable decision; replay is deterministic; audit triggers tested |
| **4. Semantic analyzer** | adapter interface, Pydantic output validation, mock provider, OpenAI-compatible provider, chunking, redaction, timeout/circuit breaker, artifact caching | fail-safe, invalid-output, prompt-injection, and evidence-validation tests pass; deterministic checks still run when provider is down |
| **5. Read API + dashboard** | decision/policy/metrics APIs, minimal dashboard (Next.js if time), health/readiness, Prometheus metrics | dashboard shows seeded data; metrics endpoints match stored runs |
| **6. Adversarial + performance** | synthetic dataset generator, held-out adversarial set, benchmark scripts, latency/throughput report | measured results recorded with hardware/config; known failure modes documented |
| **7. Packaging + submission** | Dockerfile, Compose, one-command demo, README, SUBMISSION.md (≤800 words), AI-assistance log, pinned dependencies | fresh clone runs end-to-end on sample data in under 3 minutes |

Suggested first implementation slice after approval: **Phase 1 only** — schema, SQLite bootstrap, ingestion API, idempotency/ordering, and tests. That gives a runnable, testable base before any policy logic is written.

**Progress:** Phases 1 and 2 are complete and covered by tests. The initial
Phase 3 invariant and outbox slices are also implemented. Phase 2 also
implements provisional active/idle decisions, decision revisions, and
append-only audit guards, which were originally grouped into Phase 3. The
remaining Phase 3 work is richer invariant coverage, metrics, and audit replay
tooling.

### Proposed dependencies (to be pinned with `uv add package==version`)

Runtime: `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `sqlalchemy`, `httpx`, `prometheus-client`.

Development: `pytest`, `pytest-asyncio`, `pytest-cov`, `hypothesis`, `ruff`, `mypy`.

Optional later: `locust` if a more realistic load generator is useful; the primary benchmark will be a custom async runner so latency distributions and queue behavior are under our control. No Redis/Kafka/Celery.

Exact versions will be selected at implementation time and recorded in `pyproject.toml` and `uv.lock`. The demo must run with the bundled mock semantic provider and no network access.

---

## 14. Testing Strategy

### Unit
- individual policy evaluators (positive, negative, boundary, negation, multiple occurrences);
- state transitions and guards;
- invariant rules;
- finding ID determinism;
- aggregation matrix;
- event validation and normalization;
- semantic output validation and evidence checking.

### Integration
- ingest → outbox → verify → decision → query;
- duplicate and conflict handling;
- policy bundle pinning;
- decision revisions after late events;
- persistence and restart recovery;
- semantic success, timeout, malformed output, and provider outage;
- immutability triggers.

### Adversarial
- missing consent before action;
- consent withdrawn before execution;
- contradictory claims and facts;
- implicit misleading language (semantic → `REVIEW`);
- sensitive information disclosure;
- duplicate events at arbitrary positions;
- out-of-order and gapped streams;
- post-close events;
- malformed/oversized input;
- unknown schema version;
- prompt injection inside transcripts;
- LLM returning unknown policy IDs, foreign event IDs, or fabricated quotes;
- cross-conversation event injection;
- high violation density;
- empty and single-event conversations.

### Property-based (Hypothesis)
- duplicate insertion does not change event count or findings;
- state reducer never crashes on schema-valid event permutations;
- interleaved conversations equal sequential conversations;
- aggregation is monotone under added findings;
- revision numbers are strictly increasing;
- finding IDs are stable under replay.

### Performance
- sustained ingest at multiple rates above the daily average;
- burst ingest;
- concurrent conversations;
- long transcripts (200+ turns);
- high violation density;
- semantic provider latency and degradation;
- backlog recovery after worker restart.

Measurements to report: events/s, calls/s, p50/p95/p99 ingestion latency, deterministic verification latency, semantic latency separately, error rate, queue depth over time, and resource usage where measurable. Results are stored under `docs/benchmarks/` with commit, hardware, workload, and configuration. No number is written into the README or SUBMISSION until the corresponding run exists.

### Evaluation of detection quality
The system will ship a synthetic scenario suite with expected decisions and finding IDs:

- safe conversations;
- explicit critical violations;
- implicit/ambiguous cases expected to be `REVIEW`;
- adversarial paraphrases and negations;
- multi-turn state violations;
- ordering/duplicate corruption.

A held-out set will not be used while tuning rules, to reduce the risk of overfitting. Reported metrics will include precision, recall, and confusion by category, with the caveat that labels are synthetic and manually adjudicated. This is not a claim of real-world accuracy.

---

## 15. Performance and Scale Plan

### Workload assumptions to validate

- 100,000 calls/day ≈ 1.16 calls/s average.
- 20–40 events per call is an initial assumption → roughly 23–46 events/s average.
- Burst traffic may be 10× average or more; the design must be measured, not assumed.
- Semantic analysis is one call per conversation (possibly chunked for long transcripts), not one call per event.

### Where time will go

- Ingestion: validation + SQLite write + outbox upsert.
- Deterministic verification: state reduction + policy scans; likely milliseconds for normal transcripts.
- Semantic analysis: network + model latency; dominant and highly variable.
- Aggregation/persistence: small relative cost.

### Backpressure

- Ingestion persists first and coalesces one pending job per conversation, so a burst of turns does not create a burst of verifications.
- Worker concurrency is bounded; semantic concurrency is separately bounded.
- If the outbox backlog exceeds a configured threshold, the API can return `503` with `Retry-After` rather than pretending work was accepted. This behavior is tested.
- Stale jobs are recovered after a lease timeout.

### Scaling statement

The implementation will be measured on a defined machine. Any statement about capacity will name the workload, hardware, and percentile. Horizontal scaling is described as an architectural path, not as demonstrated capacity, until multiple processes/PostgreSQL are actually benchmarked.

---

## 16. Risks, Assumptions, and Open Questions

### Requirements gaps in the brief

The problem statement deliberately leaves implementation choices open. These are the gaps that materially affect the design:

1. **No event contract is specified.** We must define sequence semantics, a close marker, and structured consent/action events, or build adapters for producers that only have raw turns.
2. **No policy catalog is supplied.** The eight initial policies are our interpretation of the categories. Severity and thresholds need product/compliance input.
3. **No consent model or jurisdiction is specified.** Consent types, scopes, and validity periods are configuration, not universal rules.
4. **No latency or availability SLO is specified.** We will report measured latencies and propose targets rather than inventing an SLA.
5. **No ground-truth dataset is supplied.** Detection quality must be measured against a synthetic, manually adjudicated suite, with the limitation stated.
6. **"High severity" is not defined.** We define the policy severity scale and the mapping to decision categories explicitly in this design.
7. **No integration surface with the voice agent or systems of record is specified.** The typed action/fact events are our proposed boundary.
8. **No retention, privacy, or multi-tenancy requirements are specified.** The demo uses synthetic data and documents these as deployment concerns.
9. **It is not stated whether decisions must be real-time or post-call.** This design chooses post-call finalization first and keeps the schema ready for checkpoints.

### Assumptions that need validation

1. **Event contract:** external agents can emit per-conversation `sequence`, typed consent/action events, and a close marker. If not, an adapter layer must normalize their stream, and the decision must record lower ordering assurance.
2. **Transcript form:** input is text with event-level timestamps, not raw audio. ASR is outside Sentinel's boundary.
3. **Language:** initial deterministic policies target English. Unsupported languages must produce `REVIEW`, not silent `PASS`.
4. **Conversation volume shape:** 20–40 events/call is a planning assumption, not a measured fact. The benchmark dataset will validate it.
5. **Consent semantics:** consent types and required scopes are campaign/product configuration, not universal constants.
6. **Semantic provider:** an OpenAI-compatible endpoint plus a deterministic offline mock is sufficient. No provider-specific features are required.
7. **Human review:** `REVIEW` decisions are adjudicated by a human process outside Sentinel. Sentinel records the queue item; it does not implement a case-management workflow in v1.
8. **Single-tenant deployment:** no multi-tenant isolation in v1. If required, `organization_id` becomes part of every key and every query, and is a significant schema change.

### Architectural risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Deterministic keyword rules miss paraphrases | false negatives | hybrid semantic layer; explicit coverage reporting; held-out adversarial evaluation |
| Semantic analyzer hallucinates or is prompt-injected | false positives/negatives | structured output, evidence validation, cap at `REVIEW`, no tool access, untrusted-data delimiters |
| Semantic provider outage | incomplete audits | fail-safe `REVIEW`, deterministic path independent, circuit breaker, mock provider for demo |
| Policy false positives harm operations | review fatigue | severity/status separation, fixtures, threshold calibration, human review |
| Policy/config changes alter historical meaning | audit integrity | immutable bundles, pinned hash, revisions, replay tests |
| SQLite single-writer contention during bursts | ingest latency/backlog | WAL, batching, coalesced jobs, benchmark; PostgreSQL path isolated behind repositories |
| Out-of-order or missing events | wrong state/decisions | explicit ordering policy, contiguous-prefix verification, `REVIEW` on gaps, revisions on late events |
| Long transcripts exceed LLM context | missed semantic coverage | deterministic chunking, per-chunk status, `REVIEW` if any required chunk fails |
| PII sent to external model | privacy/compliance breach | redaction, provider configuration, synthetic demo data, no raw logs |
| Overfitting to synthetic examples | misleading evaluation | held-out set, paraphrase generation, category-level reporting, no hardcoded benchmark claims |
| Sequence conflicts from buggy producers | ambiguous audit | reject conflicting sequences, quarantine payload, require adapter correction |
| Decision revision churn | storage growth and confusing UI | coalesce jobs, revision only on material input change, expose latest revision by default |
| "PASS" interpreted as proof of safety | misplaced trust | explicit coverage metadata, documentation, decision reasons, no zero-risk claim |

### Decisions I recommend, needing your confirmation

1. **Verification trigger:** final decision at conversation close, plus explicit re-audit and idle timeout. Active-ingest and idle runs may persist provisional `REVIEW` revisions for early visibility; they are never final.
2. **Semantic escalation:** semantic-only findings cap at `REVIEW`; only confirmed deterministic/invariant findings can produce `CRITICAL`, and a potential finding caps at `REVIEW`.
3. **Event contract:** require producer-supplied `sequence` and `conversation.ended`; reject ambiguous sequence conflicts.
4. **Persistence:** SQLAlchemy Core + versioned SQL migrations, not an ORM, to keep the PostgreSQL path credible.
5. **Dashboard scope:** backend API and one-command demo first; Next.js dashboard only after correctness milestones.
6. **Policy authoring:** YAML metadata + registered Python evaluators, not a general expression language or user-supplied code.
7. **Semantic provider:** OpenAI-compatible adapter + deterministic offline mock; demo works without network.

### Explicit non-claims

- Sentinel does not guarantee that no unsafe conversation passes. It measures detection empirically.
- Sentinel does not prove production capacity before benchmarks are run.
- Sentinel does not replace human compliance judgment for ambiguous cases.
- Sentinel does not process real customer data in the sample/demo environment.
