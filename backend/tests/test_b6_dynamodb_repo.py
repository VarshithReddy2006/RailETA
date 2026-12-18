"""B6: Unit tests for DynamoDB JourneyRepository."""

from __future__ import annotations

from decimal import Decimal
import json
from typing import Any

import pytest

from app.contract import load_openapi_examples
from app.db import JourneyRepository, mask_email, normalize_utc_iso
from app.db.memory_table import InMemoryTable
from app.schemas import JourneyPlanRequest, JourneyPlanResponse

_EXAMPLES = load_openapi_examples()


class FakeDynamoTable(InMemoryTable):
    """In-memory single-table DynamoDB stub enforcing Decimal-only numbers."""

    def __init__(self, name: str = "raileta-journeys", page_size: int = 100) -> None:
        super().__init__(name, page_size)

    @staticmethod
    def _assert_no_floats(value: Any) -> None:
        if isinstance(value, float):
            raise TypeError("Float types are not supported. Use Decimal types instead.")
        if isinstance(value, dict):
            for child in value.values():
                FakeDynamoTable._assert_no_floats(child)
        elif isinstance(value, list):
            for child in value:
                FakeDynamoTable._assert_no_floats(child)

    def put_item(self, *, Item: dict[str, Any]) -> dict[str, Any]:
        self._assert_no_floats(Item)
        return super().put_item(Item=Item)


def test_repo_resolves_table_name_and_uses_boto3_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_table = FakeDynamoTable("raileta-env-table")
    captured: dict[str, Any] = {}

    class FakeResource:
        def Table(self, name: str) -> FakeDynamoTable:
            captured["table_name"] = name
            return fake_table

    def fake_boto3_resource(service: str, **kwargs: Any) -> FakeResource:
        captured["service"] = service
        captured["kwargs"] = kwargs
        return FakeResource()

    monkeypatch.setenv("DYNAMODB_TABLE", "raileta-env-table")
    monkeypatch.delenv("DYNAMODB_TABLE_NAME", raising=False)
    monkeypatch.setattr("app.db.dynamodb_repo.boto3.resource", fake_boto3_resource)

    repo = JourneyRepository()
    assert repo.table_name == "raileta-env-table"
    assert captured["service"] == "dynamodb"
    assert captured["table_name"] == "raileta-env-table"

    monkeypatch.delenv("DYNAMODB_TABLE", raising=False)
    monkeypatch.setenv("DYNAMODB_TABLE_NAME", "raileta-fallback-table")
    repo_fallback = JourneyRepository()
    assert repo_fallback.table_name == "raileta-fallback-table"


def test_repo_requires_table_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DYNAMODB_TABLE", raising=False)
    monkeypatch.delenv("DYNAMODB_TABLE_NAME", raising=False)
    with pytest.raises(RuntimeError, match="DYNAMODB_TABLE"):
        JourneyRepository()


def test_save_journey_and_round_trip_meta_with_decimals() -> None:
    table = FakeDynamoTable()
    repo = JourneyRepository(table=table)
    req = JourneyPlanRequest.model_validate(_EXAMPLES["journey_plan_request_at_risk"])

    saved = repo.save_journey("jr_abc123", req, ttl_seconds=3600)

    assert saved["PK"] == "JOURNEY#jr_abc123"
    assert saved["SK"] == "META"
    assert saved["created_at"].endswith("Z")
    assert saved["payload"]["scenario"]["disruption_factor"] == 1.25
    assert isinstance(saved["ttl"], int)

    raw_item = table.items[("JOURNEY#jr_abc123", "META")]
    assert isinstance(raw_item["payload"]["scenario"]["disruption_factor"], Decimal)


def test_save_prediction_run_normalizes_utc_and_returns_latest_on_get_journey() -> None:
    table = FakeDynamoTable(page_size=1)  # Exercise LastEvaluatedKey pagination
    repo = JourneyRepository(table=table)

    req = JourneyPlanRequest.model_validate(_EXAMPLES["journey_plan_request_at_risk"])
    repo.save_journey("jr_abc123", req, ttl_seconds=7200)

    first_resp = JourneyPlanResponse.model_validate(_EXAMPLES["journey_plan_response_at_risk"])
    second_payload = json.loads(json.dumps(_EXAMPLES["journey_plan_response_at_risk"]))
    second_payload["model_version"] = "baseline-v1.1"
    second_payload["arrival"]["p50"] = "2026-12-19T00:25:00Z"
    second_resp = JourneyPlanResponse.model_validate(second_payload)

    # First uses +05:30 offset; second is 30 seconds later with sub-second precision
    repo.save_prediction_run("jr_abc123", "2026-12-18T17:30:00+05:30", first_resp)
    repo.save_prediction_run("jr_abc123", "2026-12-18T12:00:30.250000Z", second_resp)

    assert ("JOURNEY#jr_abc123", "PREDICTION#2026-12-18T12:00:00.000000Z") in table.items
    assert ("JOURNEY#jr_abc123", "PREDICTION#2026-12-18T12:00:30.250000Z") in table.items

    loaded = repo.get_journey("jr_abc123")
    assert loaded is not None
    assert loaded["meta"]["SK"] == "META"
    assert loaded["latest_prediction"]["SK"] == "PREDICTION#2026-12-18T12:00:30.250000Z"
    assert loaded["latest_prediction"]["model_version"] == "baseline-v1.1"

    round_tripped = JourneyPlanResponse.model_validate(loaded["latest_prediction"]["payload"])
    assert round_tripped.sections[0].lat == 17.3934
    assert round_tripped.model_version == "baseline-v1.1"


def test_get_journey_returns_none_when_not_found() -> None:
    repo = JourneyRepository(table=FakeDynamoTable())
    assert repo.get_journey("jr_missing") is None


def test_ttl_is_applied_only_for_simulated_sessions() -> None:
    table = FakeDynamoTable()
    repo = JourneyRepository(table=table)

    live_meta = {
        "train_id": "12728",
        "origin_station": "HYB",
        "destination_station": "VSKP",
        "journey_date": "2026-12-18",
        "scenario": {"mode": "LIVE"},
    }
    sim_meta = {
        "train_id": "12728",
        "origin_station": "HYB",
        "destination_station": "VSKP",
        "journey_date": "2026-12-18",
        "scenario": {"mode": "SIMULATED"},
    }

    saved_live = repo.save_journey("jr_live", live_meta, ttl_seconds=3600)
    saved_sim = repo.save_journey("jr_sim", sim_meta, ttl_seconds=3600)

    assert "ttl" not in saved_live
    assert "ttl" in saved_sim and isinstance(saved_sim["ttl"], int)


def test_save_alert_masks_email_and_rejects_forbidden_pii() -> None:
    table = FakeDynamoTable()
    repo = JourneyRepository(table=table)

    saved_alert = repo.save_alert(
        "jr_abc123",
        "al_demo01",
        _EXAMPLES["alert_subscription_response"],
    )

    assert saved_alert["PK"] == "JOURNEY#jr_abc123"
    assert saved_alert["SK"] == "ALERT#al_demo01"
    assert saved_alert["destination"] == "pa***@example.com"
    assert "passenger-demo@example.com" not in json.dumps(table.items[("JOURNEY#jr_abc123", "ALERT#al_demo01")], default=str)

    with pytest.raises(ValueError, match="PII"):
        repo.save_journey("jr_bad", {"passenger_name": "Alice"})

    with pytest.raises(ValueError, match="PII"):
        repo.save_prediction_run("jr_bad", "2026-12-18T12:00:00Z", {"phone": "9999999999"})


def test_timestamp_and_identifier_validation() -> None:
    with pytest.raises(ValueError, match="timezone"):
        normalize_utc_iso("2026-12-18T12:00:00")

    assert normalize_utc_iso("2026-12-18T17:30:00+05:30") == "2026-12-18T12:00:00.000000Z"
    assert mask_email("a@example.com") == "a***@example.com"

    repo = JourneyRepository(table=FakeDynamoTable())
    with pytest.raises(ValueError, match="journey_id"):
        repo.get_journey("bad#id")
    with pytest.raises(ValueError, match="alert_id"):
        repo.save_alert("jr_1", "", {"threshold": "AT_RISK"})
