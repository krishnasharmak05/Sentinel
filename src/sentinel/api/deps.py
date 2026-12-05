"""API dependencies."""

from __future__ import annotations

import secrets

from fastapi import Header, Request

from sentinel.domain.errors import SentinelError


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    configured = request.app.state.settings.api_key
    if configured is None:
        return
    if x_api_key is None or not secrets.compare_digest(x_api_key, configured):
        raise SentinelError(
            "UNAUTHORIZED",
            "A valid X-API-Key header is required.",
            status_code=401,
        )
