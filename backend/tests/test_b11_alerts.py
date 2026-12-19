"""B11: Tests for Amazon SNS alert publishing and POST /v1/journeys/{journey_id}/alerts."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.api import routes
from app.api.routes import get_journey_repository, get_sns_publisher
from app.contract import load_openapi_examples
from app.db import JourneyRepository
from app.main import app
from app.schemas import AlertSubscriptionResponse, ErrorEnvelope, JourneyPlanResponse
from app.services.alert_logic import ALERT_DISCLAIMER
from tests.test_b6_dynamodb_repo import FakeDynamoTable

_EXAMPLES = load_openapi_examples()


@pytest.fixture()
def alert_env() -> tuple[TestClient, FakeDynamoTable, list[dict[str, str]]]:
    table = FakeDynamoTable("raileta-b11-test")
    repo = JourneyRepository(table=table)
    published: list[dict[str, str]] = []

    def fake_publish(subject: str, message: str) -> dict[str, Any]:
        published.append({"subject": subject, "message": message})
        return {"MessageId": f"msg-{len(published)}"}

    app.dependency_overrides[get_journey_repository] = lambda: repo
    app.dependency_overrides[get_sns_publisher] = lambda: fake_publish
    try:
        yield TestClient(app), table, published
    finally:
        app.dependency_overrides.clear()


def test_subscribe_alert_publishes_to_sns_and_persists_masked_alert(
    alert_env: tuple[TestClient, FakeDynamoTable, list[dict[str, str]]],
) -> None:
    client, table, published = alert_env

    plan_req = json.loads(json.dumps(_EXAMPLES["journey_plan_request_at_risk"]))
    plan_req["journey_date"] = "2099-12-18"
    plan_req["connection"]["departure_at"] = "2099-12-19T00:55:00Z"
    planned = JourneyPlanResponse.model_validate(
        client.post("/v1/journeys/plan", json=plan_req).json()
    )

    resp = client.post(
        f"/v1/journeys/{planned.journey_id}/alerts",
        json={"destination": "passenger-demo@example.com", "channel": "EMAIL", "threshold": "AT_RISK"},
    )
    assert resp.status_code == 200
    alert = AlertSubscriptionResponse.model_validate(resp.json())
    assert alert.journey_id == planned.journey_id
    assert alert.alert_id.startswith("al_")
    assert alert.status.value == "SUBSCRIBED"
    assert alert.destination == "pa***@example.com"

    assert len(published) == 1
    assert planned.journey_id in published[0]["message"]
    assert "RailETA Connection Risk Alert" in published[0]["message"]
    assert ALERT_DISCLAIMER in published[0]["message"]
    assert "passenger-demo@example.com" not in published[0]["message"]
    assert len(published[0]["subject"]) <= 100

    alert_key = (f"JOURNEY#{planned.journey_id}", f"ALERT#{alert.alert_id}")
    assert alert_key in table.items
    stored = table.items[alert_key]
    assert stored["destination"] == "pa***@example.com"
    assert stored["payload"]["sns_message_id"] == "msg-1"
    assert "passenger-demo@example.com" not in json.dumps(stored, default=str)


def test_subscribe_alert_does_not_publish_when_threshold_not_met(
    alert_env: tuple[TestClient, FakeDynamoTable, list[dict[str, str]]],
) -> None:
    client, _, published = alert_env

    plan_req = json.loads(json.dumps(_EXAMPLES["journey_plan_request_at_risk"]))
    plan_req["journey_date"] = "2099-12-18"
    plan_req["connection"]["departure_at"] = "2099-12-25T00:55:00Z"
    planned = JourneyPlanResponse.model_validate(
        client.post("/v1/journeys/plan", json=plan_req).json()
    )
    assert planned.connection is not None
    assert planned.connection.risk_band.value not in {"HIGH_RISK", "DEPARTED"}

    resp = client.post(
        f"/v1/journeys/{planned.journey_id}/alerts",
        json={"destination": "passenger-demo@example.com", "channel": "EMAIL", "threshold": "HIGH_RISK"},
    )
    assert resp.status_code == 200
    assert published == []
    assert "nothing was published" in resp.json()["notice"]


def test_subscribe_alert_does_not_publish_for_departed_connection(
    alert_env: tuple[TestClient, FakeDynamoTable, list[dict[str, str]]],
) -> None:
    client, table, published = alert_env

    plan_req = json.loads(json.dumps(_EXAMPLES["journey_plan_request_at_risk"]))
    plan_req["journey_date"] = "2020-01-01"
    plan_req["connection"]["departure_at"] = "2020-01-01T00:05:00Z"
    planned = JourneyPlanResponse.model_validate(
        client.post("/v1/journeys/plan", json=plan_req).json()
    )
    assert planned.connection is not None
    assert planned.connection.risk_band.value == "DEPARTED"

    resp = client.post(
        f"/v1/journeys/{planned.journey_id}/alerts",
        json={"destination": "passenger-demo@example.com", "channel": "EMAIL", "threshold": "AT_RISK"},
    )
    assert resp.status_code == 200
    assert published == []
    assert "nothing was published" in resp.json()["notice"]
    alert_id = resp.json()["alert_id"]
    stored = table.items[(f"JOURNEY#{planned.journey_id}", f"ALERT#{alert_id}")]
    assert stored["payload"]["triggered"] is False
    assert stored["payload"]["sns_message_id"] is None


def test_subscribe_alert_returns_404_for_missing_journey(
    alert_env: tuple[TestClient, FakeDynamoTable, list[dict[str, str]]],
) -> None:
    client, _, published = alert_env
    resp = client.post(
        "/v1/journeys/jr_missing/alerts",
        json={"destination": "passenger-demo@example.com", "channel": "EMAIL", "threshold": "AT_RISK"},
    )
    assert resp.status_code == 404
    err = ErrorEnvelope.model_validate(resp.json())
    assert err.error.code == "JOURNEY_NOT_FOUND"
    assert published == []


def test_subscribe_alert_rejects_invalid_email_with_422(
    alert_env: tuple[TestClient, FakeDynamoTable, list[dict[str, str]]],
) -> None:
    client, _, published = alert_env
    resp = client.post(
        "/v1/journeys/jr_any/alerts",
        json={"destination": "not-an-email", "channel": "EMAIL", "threshold": "AT_RISK"},
    )
    assert resp.status_code == 422
    ErrorEnvelope.model_validate(resp.json())
    assert published == []


def test_get_sns_publisher_uses_boto3_when_topic_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes._SNS_CLIENT_CACHE.clear()
    calls: list[dict[str, Any]] = []

    class FakeSnsClient:
        def publish(self, **kwargs: Any) -> dict[str, Any]:
            calls.append(kwargs)
            return {"MessageId": "sns-123"}

    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:ap-southeast-2:123456789012:raileta-alerts")
    monkeypatch.setattr("app.api.routes.boto3.client", lambda svc: FakeSnsClient())

    pub = routes.get_sns_publisher()
    assert pub is not None
    res = pub("Subject", "Body")
    assert res == {"MessageId": "sns-123"}
    assert calls[0]["TopicArn"] == "arn:aws:sns:ap-southeast-2:123456789012:raileta-alerts"
    routes._SNS_CLIENT_CACHE.clear()
