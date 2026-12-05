"""Stable API error envelope and exception handlers."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from sentinel.domain.errors import SentinelError


def request_id(request: Request) -> str:
    return request.headers.get("x-request-id") or uuid4().hex


def safe_validation_errors(exc: ValidationError | RequestValidationError) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for error in exc.errors():
        item: dict[str, Any] = {
            "loc": [str(part) for part in error.get("loc", [])],
            "msg": error.get("msg", "invalid value"),
            "type": error.get("type", "validation_error"),
        }
        context = error.get("ctx")
        if context:
            item["ctx"] = {str(key): str(value) for key, value in context.items()}
        errors.append(item)
    return errors


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(SentinelError)
    async def _sentinel_error_handler(
        request: Request,
        exc: SentinelError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                    "request_id": request_id(request),
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def _request_validation_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "The request body or parameters are invalid.",
                    "details": {"errors": safe_validation_errors(exc)},
                    "request_id": request_id(request),
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"HTTP_{exc.status_code}",
                    "message": str(exc.detail),
                    "details": {},
                    "request_id": request_id(request),
                }
            },
        )
