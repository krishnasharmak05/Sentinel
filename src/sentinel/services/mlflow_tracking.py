"""Optional, non-blocking MLflow telemetry for semantic provider calls."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from sentinel.domain.semantic import SemanticCandidate, SemanticResponse

logger = logging.getLogger(__name__)


class SemanticCallTracker(Protocol):
    def log(
        self,
        *,
        conversation_id: UUID,
        input_hash: str,
        response: SemanticResponse,
        raw_response: str | None,
    ) -> None:
        ...


class MlflowSemanticCallTracker:
    """Track redacted semantic metadata without becoming a system dependency."""

    def __init__(self, *, tracking_uri: str, experiment: str) -> None:
        import mlflow  # type: ignore[import-not-found]

        self.mlflow = mlflow
        self.mlflow.set_tracking_uri(tracking_uri)
        self.mlflow.set_experiment(experiment)

    def log(
        self,
        *,
        conversation_id: UUID,
        input_hash: str,
        response: SemanticResponse,
        raw_response: str | None,
    ) -> None:
        try:
            with self.mlflow.start_run(run_name=str(conversation_id)):
                self.mlflow.set_tags(
                    {
                        "conversation_id": str(conversation_id),
                        "input_hash": input_hash,
                        "provider": response.provider,
                        "model": response.model,
                        "prompt_version": response.prompt_version,
                        "status": response.status.value,
                    }
                )
                self.mlflow.log_metrics({"latency_ms": response.latency_ms})
                self.mlflow.log_params(
                    {
                        "category_ids": ",".join(
                            sorted(_category_ids(response.findings))
                        ),
                        "finding_count": len(response.findings),
                    }
                )
                if raw_response is not None:
                    self.mlflow.log_text(raw_response, "redacted_provider_response.txt")
        except Exception:  # noqa: BLE001 - telemetry must never block verification
            logger.exception("MLflow semantic-call logging failed")


def _category_ids(findings: Sequence[SemanticCandidate]) -> set[str]:
    return {finding.category_id for finding in findings}
