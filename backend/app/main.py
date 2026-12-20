"""RAILETA FastAPI application.

Local: ``uvicorn app.main:app`` from the ``backend`` directory.
Lambda handler for the SAM template: ``app.main.handler``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mangum import Mangum
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.admin_routes import admin_router
from app.api.helpline_routes import helpline_admin_router, helpline_public_router
from app.api.routes import router, validate_runtime_config
from app.api.schedule_routes import checkin_public_router, schedule_admin_router
from app.api.voice_routes import voice_router
from app.contract import load_openapi_examples
from app.schemas import ErrorDetail, ErrorEnvelope, HealthResponse

logger = logging.getLogger("raileta")

_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_EMAIL_IN_PATH_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_DEFAULT_ORIGIN = "http://localhost:5173"
_REQUEST_ID_HEADER = b"x-request-id"
MAX_REQUEST_BODY_BYTES = 32_768
# Voice queries carry a short audio clip, so this one route gets a larger cap.
VOICE_QUERY_PATH = "/v1/voice/query"
MAX_VOICE_BODY_BYTES = 1_048_576
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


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


def _safe_path(value: str) -> str:
    """Sanitize logged request paths so email-like strings or control chars never reach logs."""
    return _safe_token(_EMAIL_IN_PATH_RE.sub("[REDACTED_EMAIL]", value), limit=120)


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


def _apigw_request_id(scope: dict) -> str:
    """API Gateway request id (Mangum puts the event in ``scope['aws.event']``)."""
    event = scope.get("aws.event")
    if isinstance(event, dict):
        context = event.get("requestContext")
        if isinstance(context, dict):
            value = context.get("requestId")
            if isinstance(value, str) and value:
                return _safe_token(value, 128)
    return "-"


async def _send_error_envelope(
    send,
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None,
) -> None:
    body = json.dumps(
        {
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
            }
        }
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class PayloadSizeLimitMiddleware:
    """Enforce a bounded JSON request body size before Pydantic parsing."""

    def __init__(self, app, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = (
            MAX_VOICE_BODY_BYTES
            if str(scope.get("path", "")) == VOICE_QUERY_PATH
            else self.max_bytes
        )
        request_id = (scope.get("state") or {}).get("request_id")
        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        raw_cl = headers.get(b"content-length")
        content_length = 0
        if raw_cl is not None:
            try:
                content_length = int(raw_cl.decode("ascii"))
                if content_length < 0:
                    raise ValueError("negative")
            except (UnicodeDecodeError, ValueError):
                await _send_error_envelope(
                    send,
                    status_code=400,
                    code="BAD_REQUEST",
                    message="Invalid Content-Length header.",
                    request_id=request_id,
                )
                return
            if content_length > max_bytes:
                await _send_error_envelope(
                    send,
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message=f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
                    request_id=request_id,
                )
                return

        method = str(scope.get("method", "GET")).upper()
        has_body = (
            method in _BODY_METHODS
            or content_length > 0
            or b"transfer-encoding" in headers
        )
        if not has_body:
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total_bytes = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            chunk = message.get("body") or b""
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                await _send_error_envelope(
                    send,
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message=f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
                    request_id=request_id,
                )
                return
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                break

        buffered = b"".join(chunks)
        sent = False

        async def replay_receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": buffered, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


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
        if not isinstance(state, dict):
            state = {}
            scope["state"] = state
        state["request_id"] = request_id

        status_code = 500
        response_started = False
        start = time.perf_counter()

        async def send_wrapper(message):
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                headers = list(message.get("headers") or [])
                headers.append((_REQUEST_ID_HEADER, request_id.encode("ascii")))
                headers.append((b"x-content-type-options", b"nosniff"))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            # Starlette's error middleware sits outside this one, so answer here
            # to keep X-Request-ID on 500 responses.
            logger.exception("request_id=%s unhandled exception", request_id)
            if response_started:
                raise
            await _send_error_envelope(
                send_wrapper,
                status_code=500,
                code="INTERNAL_ERROR",
                message="Internal server error.",
                request_id=request_id,
            )
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            logger.info(
                "request_id=%s apigw_request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
                request_id,
                _apigw_request_id(scope),
                _safe_token(str(scope.get("method", ""))),
                _safe_path(str(scope.get("path", ""))),
                status_code,
                duration_ms,
            )


def _request_id_from_request(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(part) for part in first.get("loc", []) if part != "body")
        msg = str(first.get("msg") or "Request validation failed.")
        detail_msg = f"{loc}: {msg}" if loc else msg
        if len(errors) > 1:
            detail_msg += f" (and {len(errors) - 1} more)"
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message=detail_msg,
                request_id=_request_id_from_request(request),
            )
        )
        return JSONResponse(status_code=422, content=envelope.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
            code = str(exc.detail["code"])
            message = str(exc.detail["message"])
        else:
            code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
            message = str(exc.detail or f"Request failed with status {exc.status_code}.")
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code=code,
                message=message,
                request_id=_request_id_from_request(request),
            )
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=envelope.model_dump(mode="json"),
            headers=exc.headers,
        )


def create_app() -> FastAPI:
    _configure_logging()
    validate_runtime_config()
    origin = allowed_origin()
    app = FastAPI(title="RAILETA", version=app_version())
    # Added innermost-first: RequestContext -> CORS -> PayloadSizeLimit -> FastAPI.
    app.add_middleware(PayloadSizeLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Accept",
            "Content-Type",
            "X-Admin-Key",
            "X-Request-ID",
            "X-Ticket-Token",
        ],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    _register_exception_handlers(app)
    app.include_router(router)
    app.include_router(admin_router)
    app.include_router(voice_router)
    app.include_router(schedule_admin_router)
    app.include_router(checkin_public_router)
    app.include_router(helpline_public_router)
    app.include_router(helpline_admin_router)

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
