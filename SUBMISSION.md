# Submission Header: Problem 4 — AI Voice Agent Safety & Invariant Verification

Candidate Name: Krishna Sharma K
Institution & Roll Identifier: VIT Chennai, 23BCE1763
GitHub Repository Link: https://github.com/krishnasharmak05/Sentinel/
Target Commit Hash: 530900bc3581083cfd8aeaac61f8de17d6f23c06

## 1. Problem Definition

Sentinel independently audits autonomous voice-agent conversations. It ingests
typed events, reconstructs ordered state, evaluates deterministic policies and
cross-event invariants, optionally adds advisory semantic analysis, and emits
reproducible decisions with evidence. It is a safety review system, not call
control software.

## 2. Solution Approach with usecase

- Events are validated, accepted idempotently, and persisted with a durable job.
- The worker leases jobs and verifies complete or idle conversations.
- Reviewers inspect decisions, evidence, coverage, and metrics in the dashboard.
- Deterministic findings are confirmed; semantic findings remain potential.

The trade-off is SQLite plus an in-process worker instead of distributed
infrastructure: this maximizes reproducibility and demo reliability, while
accepting single-node throughput limits. Incomplete analysis fails safe to
`REVIEW`.

## 3. User Interface Design wherever applicable

The Next.js dashboard shows decision totals, finding sources, verification and
semantic latency, queue status, and recent decisions. API decisions expose
event-linked evidence. A seeded demo is available with
`uv run scripts/seed_demo.py`.

## 4. System Architecture & Technical Approach

FastAPI provides bounded ingestion and read APIs. SQLite WAL mode stores the
immutable event log, policy snapshots, verification runs, findings, evidence,
semantic calls, and append-only audit records. A pure reducer derives state;
registered YAML policies and Python invariant evaluators produce findings.
Decision identity hashes conversation input, policy bundle, configuration, and
trigger, making replay and re-audit deterministic.

The Gemini integration uses its OpenAI-compatible endpoint. IDs are redacted
before provider calls, output is schema-validated, semantic category IDs are
allow-listed, multi-event quotes are validated, and provider calls occur
outside SQLite write transactions. Hashes and append-only records provide
reproducible audit identity.

## 5. Invariants, Concurrency & Edge Conditions

Tests cover idempotency, conflicting IDs/sequences, gaps, post-close events,
invalid state transitions, policy errors, evidence validation, append-only
protections, worker leases/retries/stale recovery, semantic failures,
redaction, and metrics. `PASS` requires a complete stream and analyzer
coverage. Deterministic critical findings cannot be downgraded; potential
semantic findings are capped at `REVIEW`.

Empirical proof is provided by:

`tests/unit/test_invariants.py`, `tests/unit/test_reducer.py`,
`tests/property/test_idempotency.py`, `tests/integration/test_outbox_worker.py`,
and `tests/unit/test_aggregation.py`. The focused suite passed with 25 tests;
the complete suite passed with 84 tests.

## 6. Empirical Benchmarks & Performance Metrics

The synthetic harness reports deterministic and semantic precision/recall/F1
separately and verification latency percentiles. Results are fixture evidence,
not production accuracy or capacity claims. With 9 synthetic SQLite fixtures,
semantic analysis enabled through the configured OpenAI-compatible provider,
deterministic precision/recall/F1 were 1.0/1.0/1.0 and semantic
precision/recall/F1 were 1.0/1.0/1.0. Latency was p50 8.209 seconds and p95
21.684 seconds.

## 7. Trade-Off Analysis & Scalability Limits

SQLite keeps the demo reproducible and simple, while WAL, bounded inputs,
leases, and append-only records protect correctness. The single-node write path
and in-process worker are the main 10× bottlenecks. Production remediation
would partition event storage, use a distributed queue, and horizontally scale
workers while preserving the deterministic decision contract.

## 8. AI Assistance Audit Log (Mandatory)

LLM engines and AI utilities used:

- DeepSeek V4.1 Flash Free
- GPT-5.6 Luna via OpenCode
- Semantic analysis: `deepseek/deepseek-v4.1-flash-1017-free` via TokenRouter, `gemini-4-hydrogen` via Google AI Studio API.

**AAL-0001 — Keyword detection correction:** Generated logic incorrectly
assumed a keyword hit could not itself be a violation, conflating detection
with validation. The technical fix recognized that a keyword can be the
violation signal, while validation links evidence, a versioned policy/invariant,
and the detector outcome.

**AAL-0011 — Semantic output-contract correction:** Generated logic allowed the
model to emit policy metadata, a free-form category, one event ID, and one
quote. This allowed invented canonical metadata, taxonomy fragmentation,
single-event limitations, and unstable duplicate identities. The technical fix
makes the model provide only an allow-listed category ID and multiple evidence
references; the server deterministically assigns policy metadata, category,
finding identity, and validates every event/quote.
