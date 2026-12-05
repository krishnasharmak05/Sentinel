"""Application-level errors with stable, machine-readable codes."""

from __future__ import annotations

from typing import Any


class SentinelError(Exception):
    """A deliberate application error that maps to a stable API response."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
