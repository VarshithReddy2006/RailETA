"""B12: Security, input/payload validation, strict CORS, and CloudWatch log hygiene tests."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.contract import load_openapi_examples
from app.main import MAX_REQUEST_BODY_BYTES, PayloadSizeLimitMiddleware, app, create_app
from app.schemas import ErrorEnvelope

_EXAMPLES = load_openapi_examples()
_DEPLOYED_ORIGIN = "https://main.d2ltip3dgfto05.amplifyapp.com"


def test_strict_cors_allows_only_deployed_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGIN", _DEPLOYED_ORIGIN)
    strict_app = create_app()
    client = TestClient(strict_app)

    allowed = client.get("/health", headers={"Origin": _DEPLOYED_ORIGIN})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == _DEPLOYED_ORIGIN
    assert allowed.headers["x-content-type-options"] == "nosniff"

    for disallowed_origin in ("http://localhost:5173", "https://evil.example", "null"):
        blocked = client.get("/health", headers={"Origin": disallowed_origin})
        assert "access-control-allow-origin" not in blocked.headers

        preflight = client.options(
            "/v1/journeys/plan",
            headers={
                "Origin": disallowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert preflight.status_code == 400
        assert "access-control-allow-origin" not in preflight.headers


def test_oversized_payload_returns_413_error_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGIN", _DEPLOYED_ORIGIN)
    strict_app = create_app()
    client = TestClient(strict_app)

    oversized_body = json.dumps({"train_id": "12728", "pad": "x" * MAX_REQUEST_BODY_BYTES})
    resp = client.post(
        "/v1/journeys/plan",
        content=oversized_body,
        headers={
            "Content-Type": "application/json",
            "Origin": _DEPLOYED_ORIGIN,
            "X-Request-ID": "req-too-big",
        },
    )
    assert resp.status_code == 413
    assert resp.headers["x-request-id"] == "req-too-big"
    assert resp.headers["access-control-allow-origin"] == _DEPLOYED_ORIGIN
    assert resp.headers["x-content-type-options"] == "nosniff"
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "PAYLOAD_TOO_LARGE"
    assert err.error.request_id == "req-too-big"


def _run_coro(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_chunked_streaming_oversized_body_without_content_length_returns_413() -> None:
    async def run_asgi() -> list[dict]:
        async def inner_app(scope, receive, send):  # pragma: no cover - must not be reached
            raise AssertionError("Inner app should not run when streamed body exceeds limit")

        middleware = PayloadSizeLimitMiddleware(inner_app, max_bytes=16)
        chunks = [
            {"type": "http.request", "body": b"0123456789", "more_body": True},
            {"type": "http.request", "body": b"0123456789", "more_body": False},
        ]
        sent: list[dict] = []

        async def receive():
            return chunks.pop(0)

        async def send(message):
            sent.append(message)

        await middleware(
            {"type": "http", "method": "POST", "headers": []},
            receive,
            send,
        )
        return sent

    sent_messages = _run_coro(run_asgi())
    assert sent_messages[0]["status"] == 413
    err = ErrorEnvelope.model_validate(json.loads(sent_messages[1]["body"].decode("utf-8")))
    assert err.error.code == "PAYLOAD_TOO_LARGE"


def test_invalid_content_length_returns_400() -> None:
    async def run_asgi() -> list[dict]:
        async def inner_app(scope, receive, send):  # pragma: no cover
            raise AssertionError("Inner app should not run on invalid Content-Length")

        middleware = PayloadSizeLimitMiddleware(inner_app, max_bytes=1024)
        sent: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(
            {"type": "http", "method": "POST", "headers": [(b"content-length", b"not-a-number")]},
            receive,
            send,
        )
        return sent

    sent_messages = _run_coro(run_asgi())
    assert sent_messages[0]["status"] == 400
    err = ErrorEnvelope.model_validate(json.loads(sent_messages[1]["body"].decode("utf-8")))
    assert err.error.code == "BAD_REQUEST"


@pytest.mark.parametrize("bad_train_id", ["12728;DROP", "<script>", "-123", "A" * 33, "127 28"])
def test_plan_rejects_invalid_train_id(bad_train_id: str) -> None:
    client = TestClient(app)
    payload = {**_EXAMPLES["journey_plan_request_at_risk"], "train_id": bad_train_id}
    resp = client.post("/v1/journeys/plan", json=payload, headers={"X-Request-ID": "req-bad-train"})
    assert resp.status_code == 422
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "VALIDATION_ERROR"
    assert err.error.request_id == "req-bad-train"


@pytest.mark.parametrize("bad_station", ["HYB-1", "<img", "A" * 17, "HY B", "HYB#"])
def test_plan_rejects_invalid_station_codes(bad_station: str) -> None:
    client = TestClient(app)
    payload = {**_EXAMPLES["journey_plan_request_at_risk"], "origin_station": bad_station}
    resp = client.post("/v1/journeys/plan", json=payload)
    assert resp.status_code == 422
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "VALIDATION_ERROR"


@pytest.mark.parametrize("bad_train_id", ["bad$train", "-12728", "1" * 33])
def test_train_updates_rejects_invalid_train_id(bad_train_id: str) -> None:
    client = TestClient(app)
    resp = client.get(f"/v1/trains/{bad_train_id}/updates")
    assert resp.status_code == 422
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "VALIDATION_ERROR"


@pytest.mark.parametrize("bad_station", ["HYB-1", "bad$stn", "A" * 17])
def test_transfer_config_rejects_invalid_station_code(bad_station: str) -> None:
    client = TestClient(app)
    resp = client.get(f"/v1/stations/{bad_station}/transfer-config")
    assert resp.status_code == 422
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "VALIDATION_ERROR"


def test_demo_train_id_with_hyphen_is_accepted() -> None:
    client = TestClient(app)
    payload = {
        "train_id": "demo-101",
        "origin_station": "hyb",
        "destination_station": "vskp",
        "journey_date": "2026-12-18",
    }
    resp = client.post("/v1/journeys/plan", json=payload)
    assert resp.status_code == 200
    assert resp.json()["train_id"] == "DEMO-101"


def test_malformed_json_returns_422_error_envelope() -> None:
    client = TestClient(app)
    resp = client.post(
        "/v1/journeys/plan",
        content="{not-valid-json",
        headers={"Content-Type": "application/json", "X-Request-ID": "req-bad-json"},
    )
    assert resp.status_code == 422
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "VALIDATION_ERROR"
    assert err.error.request_id == "req-bad-json"


def test_logs_redact_emails_in_path_and_never_log_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "supersecret-aws-key")
    messages: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    capture = Capture()
    logging.getLogger("raileta").addHandler(capture)
    try:
        resp = TestClient(app).get(
            "/v1/stations/alice.passenger@example.com/transfer-config?secret=supersecret-aws-key",
            headers={"X-Request-ID": "req-pii-check"},
        )
    finally:
        logging.getLogger("raileta").removeHandler(capture)

    assert resp.status_code == 422
    joined = "\n".join(messages)
    assert "req-pii-check" in joined
    assert "[REDACTED_EMAIL]" in joined
    assert "alice.passenger@example.com" not in joined
    assert "supersecret-aws-key" not in joined
    assert "duration_ms=" in joined


def test_sam_template_enforces_strict_cors_throttling_and_access_logs() -> None:
    template_path = Path(__file__).resolve().parents[2] / "infra" / "template.yaml"
    text = template_path.read_text(encoding="utf-8")
    assert 'Default: "https://main.d2ltip3dgfto05.amplifyapp.com"' in text
    assert "ThrottlingBurstLimit: 50" in text
    assert "ThrottlingRateLimit: 25" in text
    assert '"requestId":"$context.requestId"' in text
    assert '"integrationLatency":"$context.integrationLatency"' in text
