# AI Assistance Audit Log

This log records AI-assisted work on Sentinel, with particular emphasis on **user corrections, overrides, and disagreements** with AI-generated positions. The purpose is auditability: a reviewer should be able to see what the AI proposed, what the human changed, and how the final implementation reflects that decision.

**Assistant:** DeepSeek V4.1 Flash Free via OpenCode (`opencode/deepseek-v4.1-flash-free`)
**Project:** Sentinel
**Log started:** 2026-12-05 (UTC)

## Process

- Every user correction or override of an AI position is logged as a separate entry before or alongside the implementation change it affects.
- Each entry records the AI's original position, the user's correction, the resolution, the affected files, and the tests or checks performed.
- If a correction changes an architectural decision, the architecture document is updated and the entry links to the relevant section.
- This log is not a substitute for code review or test evidence. It records provenance and disagreement, not correctness.

## Entry template

```text
## AAL-NNNN — Short title

- Date:
- Area:
- AI position:
- User correction:
- Resolution:
- Files changed:
- Tests / checks:
- Status:
```

---

## AAL-0001 — A keyword hit can be a violation; validation is the evidence/policy/detector relation

- **Date:** 2026-12-05
- **Area:** architecture, policy semantics
- **AI position:** The AI wrote: "A violation is not a keyword hit. It is a relation between supporting evidence, a specific version of a policy or invariant, and a detector outcome."
- **User correction:** "A violation could be a keyword hit, perhaps like confidential information being mentioned, no guarantee that it is not a keyword hit, but a relation between evidence and a versioned policy or invariant and a detector outcome together is definitely a validation."
- **Resolution:** Accepted. Keyword detectors are legitimate detector outcomes. A keyword match may itself be the violation signal (for example, explicit disclosure of confidential information). What makes it a *validation* is that the match is linked to the evidence, the versioned policy or invariant, and a recorded detector outcome. The architecture wording was corrected so it does not dismiss keyword-based detection.
- **Files changed:** `docs/ARCHITECTURE.md` (§1 interpretation), this log.
- **Tests / checks:** Documentation-only correction; no code behavior changed in this entry.
- **Status:** Accepted and recorded.

## AAL-0002 — Decision 2 clarification: semantic findings and `CRITICAL`

- **Date:** 2026-12-05
- **Area:** decision aggregation, semantic analyzer authority
- **AI position:** Proposed that "only confirmed deterministic/invariant findings" can produce `CRITICAL`.
- **User response:** Agreed to decisions 1, 3, 4, 5, 6, and 7; asked what "only confirmed deterministic/invariant findings" means.
- **Resolution:** Accepted and locked. A semantic-only finding is advisory and caps at `REVIEW`, even if its structured evidence validates. A `CRITICAL` decision requires an authoritative deterministic policy or stateful invariant finding whose evidence meets the policy's requirements. "Confirmed" refers to evidence validation, not merely to the detector being deterministic. A *potential* deterministic finding (for example, a sensitive-value match without authorization evidence) also caps at `REVIEW`; it cannot escalate to `CRITICAL`.
- **Files changed:** `docs/ARCHITECTURE.md` (§1 interpretation, §8.3 aggregation, §16 decision 2), this log, Phase 2 aggregation code and tests.
- **Tests / checks:** `tests/unit/test_aggregation.py` covers confirmed-critical versus potential-critical behavior; `tests/integration/test_verification_api.py` covers a potential PII finding capping a closed conversation at `REVIEW`.
- **Status:** Accepted and implemented in Phase 2.

## AAL-0003 — Model switching must be plug-and-play

- **Date:** 2026-12-05
- **Area:** semantic analyzer adapter
- **AI position:** Proposed a provider-independent semantic adapter with recorded model and prompt versions.
- **User requirement:** "Make sure that model switching is just plug-and-play of the model names and API key."
- **Resolution:** Accepted. The semantic adapter will be configured by model identifier, API key, and optional base URL. Switching models or providers must not require changes to the verification engine, policy engine, state reducer, or aggregator. Model and prompt versions remain recorded on every call for auditability.
- **Files changed:** `docs/ARCHITECTURE.md` (§8.2 and §16 decision 7); Phase 4 implementation.
- **Tests / checks:** Phase 4 will include adapter contract tests using the mock provider and at least one alternative configured model name.
- **Status:** Accepted; implementation deferred to Phase 4.

## AAL-0004 — Confirmed architectural decisions

- **Date:** 2026-12-05
- **Area:** architecture approval
- **AI position:** Proposed seven decisions before implementation.
- **User response:** Agreed to 1, 3, 4, 5, 6, and 7; requested clarification on 2.
- **Resolution:**
  1. Final decision at conversation close, plus explicit re-audit and idle timeout — agreed. Active/idle provisional `REVIEW` revisions are permitted for early visibility and are never final.
  2. Semantic-only findings cap at `REVIEW` — clarified and locked in AAL-0002.
  3. Require producer-supplied `sequence` and `conversation.ended`; reject ambiguous sequence conflicts — agreed.
  4. SQLAlchemy Core + versioned migrations, no ORM — agreed.
  5. Backend API and one-command demo before the Next.js dashboard — agreed.
  6. YAML policy metadata + registered Python evaluators — agreed.
  7. OpenAI-compatible adapter + deterministic offline mock — agreed, with the plug-and-play model/API-key requirement in AAL-0003.
- **Files changed:** `docs/ARCHITECTURE.md`, this log.
- **Tests / checks:** Decisions 3 and 4 governed Phase 1; decisions 1, 2, and 6 govern Phase 2 verification.
- **Status:** Accepted and implemented through Phase 2.

## AAL-0005 — Phase 1 implementation record

- **Date:** 2026-12-05
- **Area:** event schema, ingestion, persistence, read API, tests
- **AI contribution:** Implemented Phase 1 from the approved design: strict Pydantic event models, SQLite WAL persistence with an initial migration, idempotent ingestion, sequence/event-ID conflict quarantine, out-of-order gap projection, conversation read endpoints, API-key dependency, stable error envelopes, and tests.
- **User decisions applied:** producer-supplied `sequence` and `conversation.ended` required; ambiguous sequence conflicts rejected; SQLAlchemy Core, no ORM; backend/API before dashboard.
- **Deliberate omissions:** no policy evaluation, no stateful invariant engine, no decision records, no semantic analyzer, no LLM calls, no dashboard. `POST /v1/conversations/{id}/verify` returned `501` rather than pretending to verify.
- **Files added/changed:** `src/sentinel/**`, `tests/**`, `scripts/smoke_server.py`, `pyproject.toml`, `README.md`, `.env.example`, `.gitignore`, `docs/ARCHITECTURE.md`.
- **Tests / checks:**
  - `uv run pytest` — 28 passed.
  - `uv run ruff check .` — passed.
  - `uv run mypy src` — passed.
  - `uv run scripts/smoke_server.py` — real Uvicorn server returned healthy liveness and readiness.
- **Status:** Phase 1 complete. Phase 2 (state model and deterministic policies) is next.

## AAL-0006 — Phase 2 implementation record and provisional-decision clarification

- **Date:** 2026-12-06
- **Area:** state model, deterministic policies, aggregation, persistence, APIs, tests
- **AI contribution:** Implemented Phase 2: pure reducer, explicit action transition table, consent snapshots, YAML policy bundle loading, five registered deterministic evaluators, evidence validation, decision aggregation, findings/evidence persistence, migration 2 and append-only triggers, explicit verification, idle sweep, and decision/policy APIs.
- **Implementation clarification:** Decision 1 requires the final decision at conversation close, but the user also requires a test proving a finding is detected and persisted while a conversation is still active. Resolution: post-ingest verification persists a *provisional* `REVIEW` decision and its findings for active conversations. Provisional decisions never become `PASS` or `CRITICAL`; the final decision still requires close or an explicit re-audit. Idle-timeout decisions are likewise provisional `REVIEW` and record missing close evidence rather than treating it as safety.
- **AI self-correction:** The first financial-guarantee negation heuristic treated any negation cue within 40 characters as negating the phrase, which incorrectly suppressed "Do not worry, your loan is guaranteed approval." The detector now applies negation only within the same clause, so a comma-separated reassurance does not cancel a subsequent guarantee. Covered by `tests/unit/test_policies.py`.
- **Files added/changed:** `src/sentinel/domain/{policies,findings,decisions,state}.py`, `src/sentinel/state/**`, `src/sentinel/policies/**`, `src/sentinel/services/{aggregation,verification,decisions}.py`, `src/sentinel/persistence/{schema,migrations,repositories}.py`, `src/sentinel/api/**`, `config/policies/**`, `tests/**`, `README.md`, `.env.example`, `docs/ARCHITECTURE.md`.
- **Tests / checks:**
  - `uv run pytest` — 68 passed.
  - `uv run ruff check .` — passed.
  - `uv run mypy src` — clean.
  - `uv run scripts/smoke_server.py` — real Uvicorn server returned healthy liveness and readiness.
- **Status:** Phase 2 complete. Next: stateful invariants, asynchronous outbox worker, and later the semantic analyzer.

## AAL-0007 — Initial registered invariant engine

- **Date:** 2026-12-06
- **Area:** stateful invariants and analyzer isolation
- **AI contribution:** Added an isolated registered invariant engine and the first invariant, `STATE-ANOMALY-001`, which converts conversation-level reducer issues into invariant findings with structured evidence.
- **Resolution:** Invariants run independently from YAML policies. A missing or failing invariant implementation becomes an analyzer error and cannot be treated as a no-match. Invariant findings use `invariant_id`, `DetectorKind.INVARIANT`, deterministic IDs, and the same persisted evidence path as policy findings.
- **Files changed:** `src/sentinel/invariants/**`, `src/sentinel/domain/findings.py`, `src/sentinel/services/verification.py`, `tests/unit/test_invariants.py`, `README.md`, `docs/ARCHITECTURE.md`.
- **Tests / checks:** `uv run pytest` — 69 passed; `uv run ruff check .` — passed; `uv run mypy src` — clean.
- **Status:** Initial Phase 3 slice complete.

## AAL-0008 — Phase 3 invariant catalog and durable outbox worker

- **Date:** 2026-12-06
- **Area:** invariants, outbox processing, readiness
- **AI contribution:** Added `FACT-CONTRADICTION-001` for point-in-time authoritative-fact and earlier-claim conflicts, migration 3 lease columns, a coalesced verification outbox worker, stale lease recovery, configurable retry limits, and worker-aware readiness.
- **Operational choice at that milestone:** The worker was initially opt-in while tests retained synchronous verification. AAL-0009 later changed the product default to ingestion-only persistence plus the enabled worker.
- **Files changed:** `src/sentinel/invariants/**`, `src/sentinel/workers/**`, `src/sentinel/persistence/{schema,migrations,repositories}.py`, `src/sentinel/settings.py`, `src/sentinel/api/**`, tests, README, architecture.
- **Tests / checks:** `uv run pytest` — 74 passed; `uv run ruff check .` — passed; `uv run mypy src` — clean; real-server smoke test passed.
- **Status:** Phase 3 core slice complete; metrics and broader benchmark work remain.

---

## Corrections log index

| Entry | Date | Area | Status |
|---|---|---|---|
| AAL-0001 | 2026-12-05 | Keyword-hit definition | Accepted |
| AAL-0002 | 2026-12-05 | Semantic `CRITICAL` authority | Accepted; implemented |
| AAL-0003 | 2026-12-05 | Plug-and-play model switching | Accepted |
| AAL-0004 | 2026-12-05 | Decision approvals | Accepted; implemented |
| AAL-0005 | 2026-12-05 | Phase 1 implementation | Complete |
| AAL-0006 | 2026-12-06 | Phase 2 implementation | Complete |
| AAL-0007 | 2026-12-06 | Initial invariant engine | Complete |
| AAL-0008 | 2026-12-06 | Phase 3 worker and invariants | Complete |
| AAL-0009 | 2026-12-06 | Worker/Gemini/privacy/evaluation decisions | Complete |
| AAL-0010 | 2026-12-06 | Semantic write-lock correction | Complete |
| AAL-0011 | 2026-12-06 | Deterministic semantic taxonomy and MLflow plan | In progress; uncommitted |

## AAL-0009 — Product direction decisions for worker, Gemini, privacy, and evaluation

- **Date:** 2026-12-06
- **Area:** execution model, semantic provider, privacy, evaluation, roadmap
- **User decisions:** Use outbox-worker plus ingestion-only persistence; define the invariant catalog ourselves because organizers supplied none; use Gemini through the OpenAI-compatible adapter with `LLM_API_KEY` in `.env`; redact IDs before semantic analysis while retaining original evidence; prioritize detection quality and verification latency; complete semantic analysis and evaluation before the dashboard; use SQLite only for the demo and do not add PostgreSQL.
- **Resolution:** Defaults now persist events/jobs during ingestion and run verification through the enabled worker. Semantic configuration supports Gemini's OpenAI-compatible endpoint and the offline mock. Semantic candidates are potential findings, redacted input is sent to the provider, and original event-linked evidence remains server-side. Dashboard work remains after semantic/evaluation milestones.
- **Files changed:** `src/sentinel/settings.py`, `src/sentinel/services/semantic.py`, `src/sentinel/domain/semantic.py`, `src/sentinel/workers/**`, persistence schema/migrations, tests, README, architecture.
- **Status:** Accepted and implemented for the current milestone.

## AAL-0010 — Semantic calls must not hold the SQLite write lock

- **Date:** 2026-12-06
- **Area:** verification latency and concurrency
- **AI correction:** The first semantic integration invoked the provider while the verification write transaction was open. That could make Gemini latency block ingestion.
- **Resolution:** Semantic analysis is prepared from a read snapshot before acquiring the write transaction. The input hash is rechecked before persistence; if events changed during the call, the semantic result is discarded and the run fails safe to `REVIEW`.
- **Tests / checks:** Full suite — 79 passed; synthetic evaluation and real-server smoke test passed.
- **Status:** Implemented.

## AAL-0011 — Deterministic semantic taxonomy and multi-event evidence

- **Date:** 2026-12-06
- **Area:** semantic output contract, finding identity, experiment tracking
- **Original AI-proposed structure:** The first semantic contract allowed the
  model to emit `policy_id`, `policy_version`, free-form `category`, one
  `event_id`, and one `quote`. The server accepted those fields after schema
  validation.
- **User correction:** Semantic policy metadata and category identity must be
  deterministic and tracked. A category may recur across conversations, while
  each finding occurrence must remain uniquely identifiable. Evidence may span
  multiple events. MLflow should track provider calls for later `REVIEW`
  analysis.
- **Fallacies in the original structure:** It trusted the model to generate
  canonical policy/version metadata; free-form categories could fragment the
  taxonomy; one event reference could not represent cross-turn reasoning; and
  using model title/event fields as the identity key could create unstable
  duplicates or merge distinct occurrences. It also treated provider output as
  the only experiment record despite already having a durable audit boundary.
- **Resolution:** The revised contract makes the model propose only an
  allow-listed `category_id`, severity, explanation, title, confidence, and a
  list of exact event/quote evidence references. The server supplies the
  semantic policy ID/version, canonical category, deterministic finding ID, and
  evidence validation. MLflow is planned as an optional, non-blocking
  observability sink; SQLite remains authoritative and only redacted
  prompt/response artifacts may be logged.
- **Status:** Accepted; implementation in progress and intentionally
  uncommitted for review.
