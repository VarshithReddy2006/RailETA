"""RAILETA FastAPI application.

Local: ``uvicorn app.main:app`` from the ``backend`` directory.
Lambda handler for the SAM template: ``app.main.handler``.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from starlette.datastructures import State

from app.api.routes import router
from app.contract import load_openapi_examples
from app.schemas import HealthResponse

logger = logging.getLogger("raileta")

_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9._:-]+$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_DEFAULT_ORIGIN = "http://localhost:5173"
_REQUEST_ID_HEADER = b"x-request-id"


def _configure_logging() -> None:
    logger.setLevel(logging.INFO)
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
            stream=sys.stdout,
        )


def _safe_token(value: str, limit: int = 200) -> str:
    cleaned = []
    for char in value[:limit]:
        if char.isprintable() and char not in "\r\n\t":
            cleaned.append(char)
        else:
            cleaned.append("?")
    return "".join(cleaned)


def app_version() -> str:
    raw = os.environ.get("APP_VERSION", "").strip()
    if not raw:
        contract_version = load_openapi_examples().get("contract_version")
        raw = contract_version.strip() if isinstance(contract_version, str) else ""
    if _VERSION_RE.fullmatch(raw or ""):
        return raw
    return "1.0.0"


def app_environment() -> str:
    raw = os.environ.get("APP_ENV", "").strip()
    if raw:
        return raw
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
        return "aws"
    return "local"


def allowed_origin() -> str:
    """Single browser origin from ``ALLOWED_ORIGIN`` (or ``ALLOWED_CORS_ORIGINS``). Never ``*``."""
    raw = (
        os.environ.get("ALLOWED_ORIGIN", "").strip()
        or os.environ.get("ALLOWED_CORS_ORIGINS", "").strip()
        or _DEFAULT_ORIGIN
    )
    if not _ORIGIN_RE.fullmatch(raw):
        raise RuntimeError(
            "ALLOWED_ORIGIN must be one http(s) origin with no path, query, wildcard, or trailing slash"
        )
    return raw


def _request_id_from_scope(scope: dict) -> str:
    for key, value in scope.get("headers") or []:
        if key.lower() == _REQUEST_ID_HEADER:
            incoming = value.decode("latin-1")
            if _REQUEST_ID_RE.fullmatch(incoming):
                return incoming
            break
    return str(uuid.uuid4())


class RequestContextMiddleware:
    """Assign a correlation id and log method, path, status, and latency.

    The log line never includes query strings, bodies, headers, or env values.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from_scope(scope)
        state = scope.get("state")
        if not isinstance(state, State):
            state = State()
            scope["state"] = state
        state.request_id = request_id

        status_code = 500
        start = time.perf_counter()

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers") or [])
                headers.append((_REQUEST_ID_HEADER, request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            logger.info(
                "request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
                request_id,
                _safe_token(str(scope.get("method", ""))),
                _safe_token(str(scope.get("path", ""))),
                status_code,
                duration_ms,
            )


def create_app() -> FastAPI:
    _configure_logging()
    origin = allowed_origin()
    app = FastAPI(title="RAILETA", version=app_version())
    # Added first, so it runs inside the correlation middleware.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Accept", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(router)

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=app_version(),
            environment=app_environment(),
        )

    return app


app = create_app()
handler = Mangum(app, lifespan="off")
