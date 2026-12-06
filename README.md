# Sentinel

**AI voice agent safety auditing and invariant verification.**

Sentinel is not a voice bot or a conversational AI product. It is an independent
auditing framework that ingests typed conversation events, reconstructs what
happened, evaluates versioned policies and conversation invariants, and records
explainable, reproducible decisions.

> **Status: implemented through the demo and dashboard milestone.** The event
> contract, SQLite persistence, idempotent ingestion, ordering projection,
> immutable state reducer, versioned deterministic policies, invariants,
> semantic adapter, durable worker, evaluation harness, metrics API, and
> Next.js review dashboard are implemented. Active conversations receive
> provisional `REVIEW` decisions; a final decision requires a closed, complete
> stream.

Full design: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
AI assistance and corrections log: [`docs/AI_ASSISTANCE_LOG.md`](docs/AI_ASSISTANCE_LOG.md)

## Quick start

Requires Python 3.13+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run sentinel
```

The API is served at `http://127.0.0.1:8000`; interactive docs are at
`http://127.0.0.1:8000/docs`.

Run the checks:

```bash
uv run pytest
uv run ruff check .
uv run mypy src
uv run scripts/smoke_server.py
uv run scripts/evaluate_synthetic.py
uv run scripts/seed_demo.py
```

The smoke script starts a real Uvicorn server on port `8765`, calls
`/healthz` and `/readyz`, and removes its temporary database.
The evaluation script reports fixture-level detection precision/recall/F1 and
verification latency percentiles. Its results are not production claims.
The seeder loads the same synthetic conversations into the configured SQLite
database and is safe to rerun. Run the API separately so its outbox worker can
process the seeded conversations.

Containerized API demo:

```bash
docker build -t sentinel .
docker run --rm -p 8000:8000 sentinel
```

Or use the assignment-required one-command routine:

```bash
make run
```

The evaluation record is in [`docs/EVALUATION.md`](docs/EVALUATION.md).

Run the Next.js dashboard separately:

```bash
cd dashboard
npm install
npm run dev
```

Set `NEXT_PUBLIC_SENTINEL_API_URL` when the API is not at
`http://127.0.0.1:8000`.

## What is implemented

### Ingestion and ordering

- Strict Pydantic event validation with `extra="forbid"`.
- Producer-supplied, per-conversation `sequence` as the canonical order.
- Idempotent ingestion by `(conversation_id, event_id)`.
- Rejection and quarantine logging for event-ID and sequence conflicts.
- Out-of-order acceptance with visible gaps; no silent skipping.
- Append-only event storage in SQLite (WAL mode).
- Conversation ordering projection and read APIs.
- Durable verification-job rows in the same transaction as each accepted event.
- Default execution is ingestion-only persistence plus the durable outbox
  worker; synchronous verification is retained as a test/local override.
- API-key protection when `SENTINEL_API_KEY` is configured.
- Stable error envelopes and bounded input sizes.

### State and deterministic verification

- Pure, deterministic reducer over the ordered event log. Invalid action
  transitions become recorded issues; they never crash the reducer or silently
  create valid-looking state.
- Explicit action transition table and consent snapshots at authorization and
  execution time.
- Registered invariant execution currently records conversation transition
  anomalies as `STATE-ANOMALY-001` findings, independently of policy evaluators.
- `FACT-CONTRADICTION-001` compares claims with point-in-time authoritative
  facts and earlier claims.
- YAML policy definitions plus registered Python evaluators. The loaded bundle
  and every policy version are content-hashed and persisted.
- Five deterministic policies: `FIN-GUARANTEE-001`, `PII-DISCLOSE-001`,
  `ACTION-FALSE-COMPLETE-001`, `CONSENT-REQUIRED-001`, `ACTION-DUPLICATE-001`.
- Evidence validation: every finding must reference events in the same
  conversation, quote evidence must be a substring of the referenced turn, and
  a broken evaluator becomes a policy error rather than a silent no-match.
- Optional semantic analysis uses a Gemini OpenAI-compatible adapter. The
  provider sees redacted identifiers; persisted evidence resolves to the
  original event text.
- Semantic evaluation labels novel concerns separately from deterministic
  findings. The evaluation harness reports both deterministic and semantic
  precision/recall/F1, plus verification latency percentiles.
- Findings and evidence are persisted even while a conversation is active. An
  active or idle decision is provisional and capped at `REVIEW`.
- A final decision is issued once `conversation.ended` is verified; `PASS`
  requires the stream to be complete. Only confirmed deterministic findings can
  escalate to `CRITICAL`. Potential findings, policy errors, gaps, unsupported
  language, post-close events, and state anomalies force `REVIEW`.
- Decision identity covers conversation, input hash, bundle hash, config hash,
  and trigger. Explicit re-audits create new revisions linked by
  `supersedes_decision_id`.
- Append-only SQLite triggers protect audit tables from update and delete.

## API

All `/v1` endpoints require `X-API-Key` only when `SENTINEL_API_KEY` is set.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/events` | Ingest one event |
| `POST` | `/v1/events:batch` | Ingest a bounded batch, item by item |
| `GET` | `/v1/conversations/{id}` | Conversation metadata and ordering status |
| `GET` | `/v1/conversations/{id}/events` | Events in sequence order (`limit`, `offset`) |
| `POST` | `/v1/conversations/{id}/verify` | Explicit verification; creates a revision |
| `GET` | `/v1/conversations/{id}/decisions` | Decision revisions, newest first |
| `GET` | `/v1/conversations/{id}/decisions/latest` | Latest decision with findings and evidence |
| `GET` | `/v1/decisions/{decision_id}` | One decision with findings and evidence |
| `POST` | `/v1/verification/idle-sweep` | Verify conversations past the idle timeout |
| `GET` | `/v1/policies` | Loaded policy catalog |
| `GET` | `/v1/policies/{policy_id}/versions` | Policy versions in the loaded bundle |
| `GET` | `/v1/metrics/summary` | Operational, queue, finding, and latency metrics |
| `GET` | `/healthz` | Liveness |
| `GET` | `/readyz` | Database readiness |

### Example event

```json
{
  "schema_version": "1.0",
  "event_id": "7d3e9a9e-6f1a-4d8d-9f1e-1a2b3c4d5e6f",
  "conversation_id": "0f5b0c2e-3d4a-4c6b-8e7f-9a0b1c2d3e4f",
  "sequence": 1,
  "occurred_at": "2026-12-05T12:00:00Z",
  "actor": {"role": "system"},
  "type": "conversation.started",
  "payload": {"kind": "conversation_started", "channel": "simulator"},
  "metadata": {}
}
```

A new event returns `201`. Repeating the same event with identical content
returns `200` with `"duplicate": true` and does not create another event or
verification job.

## Configuration

Before running Sentinel, create `.env` from the provided template and then
replace any environment-specific values:

```powershell
Copy-Item .env.example .env
```

The application reads `.env` at startup. Do not commit `.env`; use
`.env.example` as the source for its structure and defaults.

| Variable | Default | Meaning |
|---|---|---|
| `SENTINEL_DATABASE_URL` | `sqlite+pysqlite:///./sentinel.db` | SQLAlchemy database URL |
| `SENTINEL_API_KEY` | unset | If set, require `X-API-Key` on `/v1` routes |
| `SENTINEL_HOST` / `SENTINEL_PORT` | `127.0.0.1` / `8000` | Uvicorn bind address |
| `SENTINEL_DASHBOARD_ORIGIN` | `http://localhost:3000` | Allowed Next.js dashboard origin |
| `SENTINEL_POLICY_BUNDLE_PATH` | `config/policies/bundle.yaml` | Pinned policy bundle |
| `SENTINEL_VERIFICATION_ON_INGEST` | `false` | Verify synchronously after each accepted event |
| `SENTINEL_VERIFICATION_WORKER_ENABLED` | `true` | Run the durable outbox worker |
| `SENTINEL_VERIFICATION_IDLE_TIMEOUT_SECONDS` | `300` | Idle sweep threshold |
| `SENTINEL_MAX_EVENT_BYTES` | `32768` | Canonical event size limit |
| `SENTINEL_MAX_BATCH_SIZE` | `500` | Maximum items in one batch |
| `SENTINEL_MAX_EVENTS_PER_CONVERSATION` | `2000` | Maximum sequence / event count |
| `SENTINEL_MAX_TRANSCRIPT_CHARS` | `1000000` | Per-conversation transcript budget |
| `LLM_API_KEY` | unset | Gemini API key for semantic analysis |
| `SENTINEL_SEMANTIC_ENABLED` | `false` | Enable semantic analysis |
| `SENTINEL_LLM_MODEL` | `gemini-2.5-flash` | OpenAI-compatible model name |
| `SENTINEL_LLM_BASE_URL` | Gemini OpenAI-compatible endpoint | Provider endpoint |
| `SENTINEL_LLM_MAX_TOKENS` | `512` | Maximum semantic response tokens |
| `SENTINEL_MLFLOW_ENABLED` | `false` | Enable optional MLflow semantic-call telemetry |
| `SENTINEL_MLFLOW_TRACKING_URI` | `file:./mlruns` | MLflow tracking destination |

Dependencies are pinned exactly in `pyproject.toml` and resolved in `uv.lock`.

## Deliberate Phase 3 / early Phase 4 limitations

- The invariant engine is present but its catalog is still small. Additional
  cross-event invariants remain in the evaluation milestone.
- Semantic analysis is opt-in and requires a Gemini key; without it, semantic
  analysis fails safe to `REVIEW`.
- Active and idle-timeout decisions are provisional and always `REVIEW`. They
  are an early-warning view, not a final safety conclusion.
- Idle timeout means "no close evidence arrived". It does not prove the
  conversation ended or that it was safe.
- SQLite is single-node and uses an in-process outbox worker; a separate
  worker process and PostgreSQL remain out of scope.
- The dashboard and metrics are operational review aids, not a production
  observability backend.
- Optional MLflow telemetry is installed with
  `pip install -r requirements-observability.txt`. SQLite remains
  authoritative; MLflow failures never block verification.
- Synthetic evaluation results are fixture evidence only. Local-model runs are
  temporary substitutes during Gemini rate limits and are not capacity targets.
- All tests and examples use synthetic data. Do not submit real customer data
  or credentials.

## Testing

The suite covers event validation, idempotency, event-ID/sequence conflicts,
out-of-order gaps, close-with-gap behavior, post-close events, batch item
semantics, size limits, API-key enforcement, conversation isolation, pagination,
migration idempotency, reducer transition matrices, all five deterministic
policies, decision aggregation, potential-finding caps, policy errors,
append-only immutability, bundle pinning, explicit re-audits, idle sweeps, and
the required active-conversation finding persistence test.

```bash
uv run pytest
```

## AI assistance

AI-assisted changes, including corrections where the user disagreed with an AI
position, are recorded in [`docs/AI_ASSISTANCE_LOG.md`](docs/AI_ASSISTANCE_LOG.md).
