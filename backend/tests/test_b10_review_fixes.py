"""Review-fix tests for PR #5: persistence ordering, TTL, ids, config, errors."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.api import routes
from app.api.routes import get_journey_repository, validate_runtime_config
from app.contract import load_openapi_examples
from app.db import JourneyRepository, mask_email
from app.main import app
from app.schemas import JourneyPlanResponse
from app.services.data_provider import RecordValidationError, TimestampOrderError
from tests.test_b6_dynamodb_repo import FakeDynamoTable

_EXAMPLES = load_openapi_examples()


class CountingTable(FakeDynamoTable):
    def __init__(self) -> None:
        super().__init__("raileta-b10-test")
        self.query_calls: list[dict[str, Any]] = []

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.query_calls.append(kwargs)
        return super().query(**kwargs)


@pytest.fixture()
def client_and_table():
    table = CountingTable()
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app), table
    finally:
        app.dependency_overrides.clear()


def _plan(client: TestClient) -> JourneyPlanResponse:
    resp = client.post("/v1/journeys/plan", json=_EXAMPLES["journey_plan_request_at_risk"])
    assert resp.status_code == 200
    return JourneyPlanResponse.model_validate(resp.json())


def test_autouse_fixture_clears_aws_env() -> None:
    assert "DYNAMODB_TABLE" not in os.environ
    assert "AWS_LAMBDA_FUNCTION_NAME" not in os.environ


def test_prediction_sort_key_is_call_time_and_runs_do_not_overwrite(client_and_table) -> None:
    client, table = client_and_table
    before = datetime.now(timezone.utc)
    planned = _plan(client)
    body = {"preset_id": "severe_fog", "delay_minutes": 90, "disruption_factor": 1.5}
    first = client.post(f"/v1/journeys/{planned.journey_id}/simulate", json=body)
    second = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate", json={**body, "delay_minutes": 120}
    )
    assert first.status_code == second.status_code == 200

    keys = sorted(sk for (pk, sk) in table.items if sk.startswith("PREDICTION#"))
    assert len(keys) == 3
    assert datetime.fromisoformat(keys[0].removeprefix("PREDICTION#")) >= before
    latest = client.get(f"/v1/journeys/{planned.journey_id}")
    assert latest.json() == second.json()


def test_get_journey_reads_a_constant_number_of_items(client_and_table) -> None:
    client, table = client_and_table
    planned = _plan(client)
    for _ in range(3):
        client.post(
            f"/v1/journeys/{planned.journey_id}/simulate",
            json={"preset_id": "severe_fog", "delay_minutes": 60, "disruption_factor": 1.2},
        )
    table.query_calls.clear()
    assert client.get(f"/v1/journeys/{planned.journey_id}").status_code == 200
    assert len(table.query_calls) == 1
    assert table.query_calls[0]["Limit"] == 1
    assert table.query_calls[0]["ScanIndexForward"] is False


def test_simulate_refreshes_meta_ttl(client_and_table) -> None:
    client, table = client_and_table
    planned = _plan(client)
    key = (f"JOURNEY#{planned.journey_id}", "META")
    table.items[key]["ttl"] = 1_000  # pretend the original TTL is almost reached
    resp = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={"preset_id": "severe_fog", "delay_minutes": 60, "disruption_factor": 1.2},
    )
    # Expired META is treated as absent, so simulate answers 404 before the refresh.
    assert resp.status_code == 404

    table.items[key]["ttl"] = int(datetime.now(timezone.utc).timestamp()) + 60
    resp = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={"preset_id": "severe_fog", "delay_minutes": 60, "disruption_factor": 1.2},
    )
    assert resp.status_code == 200
    assert int(table.items[key]["ttl"]) > int(datetime.now(timezone.utc).timestamp()) + 80_000


def test_expired_items_are_hidden_on_read() -> None:
    table = FakeDynamoTable()
    repo = JourneyRepository(table=table)
    repo.save_journey(
        "jr_old",
        {"train_id": "1", "scenario": {"mode": "SIMULATED"}},
        ttl_seconds=3600,
    )
    assert repo.get_journey("jr_old") is not None
    table.items[("JOURNEY#jr_old", "META")]["ttl"] = 1_000
    assert repo.get_journey("jr_old") is None


def test_refresh_ttl_is_a_noop_without_ttl() -> None:
    table = FakeDynamoTable()
    repo = JourneyRepository(table=table)
    repo.save_journey("jr_live", {"train_id": "1", "scenario": {"mode": "LIVE"}}, ttl_seconds=3600)
    assert repo.refresh_journey_ttl("jr_live", 3600) is False
    assert "ttl" not in table.items[("JOURNEY#jr_live", "META")]


def test_mask_email_never_returns_non_email_in_plain_text() -> None:
    assert "9999999999" not in mask_email("+919999999999")
    assert mask_email("+919999999999").endswith("99")
    assert mask_email("abc") == "***"


@pytest.mark.parametrize("bad_id", ["a" * 65, "bad%23id", "has space"])
def test_journey_id_is_validated(client_and_table, bad_id: str) -> None:
    client, _ = client_and_table
    assert client.get(f"/v1/journeys/{bad_id}").status_code == 422
    assert (
        client.post(f"/v1/journeys/{bad_id}/simulate", json={"preset_id": "clear"}).status_code
        == 422
    )


def test_unknown_but_well_formed_id_is_404(client_and_table) -> None:
    client, _ = client_and_table
    assert client.get("/v1/journeys/jr_does_not_exist").status_code == 404


def test_timestamp_order_retry_uses_exception_type_not_message(monkeypatch) -> None:
    calls: list[Any] = []

    def fake_get_train_updates(train_id: str, **kwargs: Any):
        calls.append(kwargs)
        if "retrieved_at" not in kwargs:
            raise TimestampOrderError("observed_at later")
        return "ok"

    monkeypatch.setattr(routes, "get_train_updates", fake_get_train_updates)
    assert routes._load_updates_for_route("12728") == "ok"
    assert "retrieved_at" in calls[-1]

    def message_lookalike(train_id: str, **kwargs: Any):
        raise RecordValidationError("something later than retrieved_at, but another error")

    monkeypatch.setattr(routes, "get_train_updates", message_lookalike)
    with pytest.raises(RecordValidationError):
        routes._load_updates_for_route("12728")


def test_runtime_config_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    validate_runtime_config()

    monkeypatch.setenv("PREDICTOR_MODE", "nope")
    with pytest.raises(RuntimeError, match="PREDICTOR_MODE"):
        validate_runtime_config()
    monkeypatch.delenv("PREDICTOR_MODE")

    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "fn")
    with pytest.raises(RuntimeError, match="DYNAMODB_TABLE"):
        validate_runtime_config()
    monkeypatch.setenv("DYNAMODB_TABLE", "t")
    validate_runtime_config()


def test_http_errors_keep_headers_and_validation_reports_extra_errors() -> None:
    client = TestClient(app)
    resp = client.post("/health")
    assert resp.status_code == 405
    assert "allow" in resp.headers
    assert resp.json()["error"]["code"] == "HTTP_ERROR"

    bad = client.post("/v1/journeys/plan", json={})
    assert bad.status_code == 422
    assert "more)" in bad.json()["error"]["message"]