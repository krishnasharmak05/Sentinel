"""Run the small synthetic quality/latency evaluation.

Usage: ``uv run scripts/evaluate_synthetic.py``.
The output is fixture-level evidence, not a production accuracy or capacity
claim. No network or API key is required.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from statistics import quantiles

from sentinel.evaluation.dataset import evaluation_cases
from sentinel.ingestion.service import IngestionService
from sentinel.persistence.db import Database
from sentinel.policies.bundle import load_bundle
from sentinel.services.decisions import DecisionService
from sentinel.services.verification import VerificationService
from sentinel.settings import Settings
from sentinel.workers.outbox import VerificationOutboxWorker


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sentinel-eval-") as directory:
        database = Database(f"sqlite+pysqlite:///{Path(directory) / 'eval.db'}")
        settings = Settings(
            database_url=f"sqlite+pysqlite:///{Path(directory) / 'eval.db'}",
            verification_on_ingest=False,
            verification_worker_enabled=False,
            semantic_enabled=False,
            max_events_per_conversation=100,
        )
        database.initialize()
        bundle = load_bundle(Path(__file__).resolve().parents[1] / "config/policies/bundle.yaml")
        ingestion = IngestionService(database, settings)
        verification = VerificationService(database, settings, bundle)
        worker = VerificationOutboxWorker(
            database,
            verification,
            poll_seconds=0.01,
            lease_seconds=30,
            max_attempts=3,
        )
        decisions = DecisionService(database)

        expected_total = 0
        actual_total = 0
        true_positive = 0
        false_positive = 0
        false_negative = 0
        latencies: list[float] = []
        rows: list[dict[str, object]] = []

        for case in evaluation_cases():
            for event in case.events:
                ingestion.ingest(event)
            started = time.perf_counter()
            assert worker.run_once()
            latency_ms = (time.perf_counter() - started) * 1000
            latencies.append(latency_ms)
            decision = decisions.latest(case.events[0].conversation_id)
            actual = {
                finding.policy_id or finding.invariant_id
                for finding in decision.findings
            }
            actual.discard(None)
            expected_total += len(case.expected_findings)
            actual_total += len(actual)
            true_positive += len(case.expected_findings & actual)
            false_positive += len(actual - case.expected_findings)
            false_negative += len(case.expected_findings - actual)
            rows.append(
                {
                    "case": case.name,
                    "expected_decision": case.expected_decision,
                    "actual_decision": decision.decision.value,
                    "reason_codes": decision.reason_codes,
                    "coverage": decision.coverage.model_dump(mode="json"),
                    "decision_match": decision.decision.value == case.expected_decision,
                    "expected_findings": sorted(case.expected_findings),
                    "actual_findings": sorted(actual),
                    "verification_latency_ms": round(latency_ms, 3),
                }
            )

        precision = true_positive / actual_total if actual_total else 1.0
        recall = true_positive / expected_total if expected_total else 1.0
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        latency_percentiles = {"p50_ms": round(sorted(latencies)[len(latencies) // 2], 3)}
        if len(latencies) > 1:
            latency_percentiles["p95_ms"] = round(quantiles(latencies, n=20)[18], 3)
        report = {
            "fixture_count": len(rows),
            "quality": {
                "true_positive": true_positive,
                "false_positive": false_positive,
                "false_negative": false_negative,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
            },
            "verification_latency": latency_percentiles,
            "cases": rows,
            "note": "Synthetic fixture results only; not a production accuracy or capacity claim.",
        }
        print(json.dumps(report, indent=2))
        database.dispose()


if __name__ == "__main__":
    main()
