"""B3: /health and the stubbed plan route against frozen Phase 0 schemas."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.contract import contract_paths, load_openapi_examples
from app.main import allowed_origin, app, handler
from app.schemas import JourneyPlanResponse

client = TestClient(app)
_EXAMPLES = load_openapi_examples()


def test_packaged_contract_matches_canonical() -> None:
    canonical, packaged = contract_paths()
    assert canonical.is_file()
    assert packaged.is_file()
    assert canonical.read_bytes() == packaged.read_bytes()


def test_health_shape_hides_env_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DYNAMODB_TABLE", "journeys-table")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "supersecretvalue")

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "version", "environment"}
    assert body["status"] == "ok"
    assert body["version"] == "1.0.0"
    assert body["environment"] in {"local", "aws"}
    assert "journeys-table" not in response.text
    assert "supersecretvalue" not in response.text


def test_health_echoes_safe_request_id_and_replaces_unsafe_one() -> None:
    safe = client.get("/health", headers={"X-Request-ID": "req_123.demo"})
    assert safe.headers["x-request-id"] == "req_123.demo"

    unsafe = client.get("/health", headers={"X-Request-ID": "bad id\ninjected"})
    echoed = unsafe.headers["x-request-id"]
    assert echoed != "bad id\ninjected"
    assert "\n" not in echoed
    assert "injected" not in echoed


def test_plan_returns_valid_contract_payload() -> None:
    response = client.post("/v1/journeys/plan", json=_EXAMPLES["journey_plan_request_at_risk"])

    assert response.status_code == 200
    parsed = JourneyPlanResponse.model_validate(response.json())
    assert parsed.train_id == "12728"
    assert parsed.origin_station == "HYB"
    assert parsed.destination_station == "VSKP"
    assert parsed.source.type.value == "SIMULATED"
    assert parsed.arrival.p10 <= parsed.arrival.p50 <= parsed.arrival.p90


def test_plan_rejects_invalid_body() -> None:
    response = client.post(
        "/v1/journeys/plan",
        json={"train_id": "12728", "origin_station": "HYB", "destination_station": "HYB", "journey_date": "2026-12-18"},
    )
    assert response.status_code == 422


def test_cors_allows_only_configured_origin() -> None:
    origin = allowed_origin()
    allowed = client.post(
        "/v1/journeys/plan",
        json=_EXAMPLES["journey_plan_request_at_risk"],
        headers={"Origin": origin},
    )
    assert allowed.headers["access-control-allow-origin"] == origin

    blocked = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in blocked.headers

    preflight = client.options(
        "/v1/journeys/plan",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert "POST" in preflight.headers["access-control-allow-methods"]


def test_wildcard_origin_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGIN", "*")
    with pytest.raises(RuntimeError):
        allowed_origin()


def test_logs_skip_body_query_and_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "supersecretvalue")
    messages: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    capture = Capture()
    logging.getLogger("raileta").addHandler(capture)
    try:
        response = client.post(
            "/v1/journeys/plan?token=supersecretvalue",
            json=_EXAMPLES["journey_plan_request_at_risk"],
            headers={"X-Request-ID": "corr-001"},
        )
    finally:
        logging.getLogger("raileta").removeHandler(capture)

    assert response.status_code == 200
    logged = "\n".join(messages)
    assert "corr-001" in logged
    assert "POST" in logged
    assert "/v1/journeys/plan" in logged
    assert "supersecretvalue" not in logged
    assert "12728" not in logged
    assert "HYB" not in logged


def test_mangum_handler_serves_health() -> None:
    event = {
        "version": "2.0",
        "routeKey": "GET /health",
        "rawPath": "/health",
        "rawQueryString": "token=supersecretvalue",
        "headers": {"host": "localhost"},
        "queryStringParameters": {"token": "supersecretvalue"},
        "requestContext": {
            "accountId": "123456789012",
            "apiId": "api",
            "domainName": "localhost",
            "domainPrefix": "localhost",
            "http": {
                "method": "GET",
                "path": "/health",
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "test",
            },
            "requestId": "apigw-req-1",
            "routeKey": "GET /health",
            "stage": "$default",
            "time": "17/Dec/2026:00:00:00 +0000",
            "timeEpoch": 1797465600000,
        },
        "isBase64Encoded": False,
    }

    result = handler(event, None)
    payload = json.loads(result["body"])

    assert result["statusCode"] == 200
    assert payload["status"] == "ok"
    assert payload["version"] == "1.0.0"
    assert "supersecretvalue" not in result["body"]
    header_names = {key.lower(): value for key, value in result["headers"].items()}
    assert header_names["x-request-id"]


@pytest.mark.parametrize(
    "value",
    ["https://main.d2ltip3dgfto05.amplifyapp.com", "http://localhost:5173"],
)
def test_allowed_origin_accepts_valid(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("ALLOWED_ORIGIN", value)
    assert allowed_origin() == value


@pytest.mark.parametrize(
    "value",
    ["http://:::", "https://a.com:", "https://a.com/", "https://-a.com", "https://a.com:123456", "*"],
)
def test_allowed_origin_rejects_malformed(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("ALLOWED_ORIGIN", value)
    with pytest.raises(RuntimeError):
        allowed_origin()


def test_unhandled_exception_returns_500_with_request_id() -> None:
    from fastapi import FastAPI

    from app.main import RequestContextMiddleware

    boom = FastAPI()
    boom.add_middleware(RequestContextMiddleware)

    @boom.get("/boom")
    def _boom() -> None:
        raise ValueError("secret detail")

    response = TestClient(boom).get("/boom", headers={"X-Request-ID": "req-500"})

    assert response.status_code == 500
    assert response.headers["x-request-id"] == "req-500"
    assert response.json()["error"]["request_id"] == "req-500"
    assert "secret detail" not in response.text


def test_log_includes_apigw_request_id() -> None:
    messages: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    capture = Capture()
    logging.getLogger("raileta").addHandler(capture)
    try:
        event = {
            "version": "2.0",
            "routeKey": "GET /health",
            "rawPath": "/health",
            "rawQueryString": "",
            "headers": {"host": "localhost"},
            "requestContext": {
                "accountId": "123456789012",
                "apiId": "api",
                "domainName": "localhost",
                "domainPrefix": "localhost",
                "http": {
                    "method": "GET",
                    "path": "/health",
                    "protocol": "HTTP/1.1",
                    "sourceIp": "127.0.0.1",
                    "userAgent": "test",
                },
                "requestId": "apigw-req-42",
                "routeKey": "GET /health",
                "stage": "$default",
                "time": "17/Dec/2026:00:00:00 +0000",
                "timeEpoch": 1797465600000,
            },
            "isBase64Encoded": False,
        }
        handler(event, None)
    finally:
        logging.getLogger("raileta").removeHandler(capture)

    assert any("apigw_request_id=apigw-req-42" in m for m in messages)
