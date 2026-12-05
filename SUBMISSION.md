# Problem 4 — AI Voice Agent Safety & Invariant Verification

**Candidate:** [Full Name]  
**Institution / Roll:** [College | Roll Number]  
**Repository:** [GitHub URL]  
**Target commit:** [Frozen SHA]

## 1. Problem definition

Sentinel independently audits autonomous voice-agent conversations. It ingests
typed events, reconstructs ordered state, evaluates deterministic policies and
cross-event invariants, optionally adds advisory semantic analysis, and emits
reproducible decisions with evidence. It is a safety review system, not call
control software.

## 2. Approach and use case

Events are accepted idempotently and persisted in SQLite with a durable
verification job. An outbox worker leases jobs and verifies complete or idle
conversations. Reviewers inspect decisions, findings, evidence, coverage, and
worker/provider metrics through the API or dashboard. Deterministic findings
are confirmed; semantic findings are potential and cannot escalate to
`CRITICAL`. Incomplete analysis fails safe to `REVIEW`.

## 3. User interface

The Next.js dashboard shows decision totals, finding sources, verification and
semantic latency, queue status, and recent decisions. API decisions expose
event-linked evidence. A seeded demo is available with
`uv run scripts/seed_demo.py`.

## 4. Architecture and technical approach

FastAPI provides bounded ingestion and read APIs. SQLite WAL mode stores the
immutable event log, policy snapshots, verification runs, findings, evidence,
semantic calls, and append-only audit records. A pure reducer derives state;
registered YAML policies and Python invariant evaluators produce findings.
Decision identity hashes conversation input, policy bundle, configuration, and
trigger, making replay and re-audit deterministic.

The Gemini integration uses its OpenAI-compatible endpoint. IDs are redacted
before provider calls, output is schema-validated, quotes resolve against
original server-side text, and provider calls occur outside SQLite write
transactions.

## 5. Invariants and edge conditions

Tests cover idempotency, conflicting IDs/sequences, gaps, post-close events,
invalid state transitions, policy errors, evidence validation, append-only
protections, worker leases/retries/stale recovery, semantic failures,
redaction, and metrics. `PASS` requires a complete stream and analyzer
coverage. Deterministic critical findings cannot be downgraded; potential
semantic findings are capped at `REVIEW`.

## 6. Empirical measurements

The synthetic harness reports deterministic and semantic precision/recall/F1
separately and verification latency percentiles. Results are fixture evidence,
not production accuracy or capacity claims. The local model is only a
temporary substitute during Gemini rate limits; Gemini is the target provider.

## 7. Trade-offs and scalability limits

SQLite keeps the demo reproducible and simple, while WAL, bounded inputs,
leases, and append-only records protect correctness. The single-node write path
and in-process worker are the main 10× bottlenecks. Production remediation
would partition event storage, use a distributed queue, and horizontally scale
workers while preserving the deterministic decision contract.

## 8. AI assistance audit

AI assistance is recorded in `docs/AI_ASSISTANCE_LOG.md`. One generated
semantic integration incorrectly held a SQLite write transaction during the
provider call; testing exposed the concurrency risk, so the call moved to a
read-snapshot phase with an input-hash recheck before persistence.
