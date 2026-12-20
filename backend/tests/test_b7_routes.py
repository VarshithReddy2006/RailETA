"""B7: Integration tests for all 5 FastAPI routes, ErrorEnvelope, and DynamoDB round-trips."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.contract import load_openapi_examples
from app.db import JourneyRepository
from app.main import app
from app.schemas import (
    ErrorEnvelope,
    JourneyPlanResponse,
    TrainUpdatesResponse,
    TransferConfigResponse,
)
from tests.test_b6_dynamodb_repo import FakeDynamoTable

_EXAMPLES = load_openapi_examples()


@pytest.fixture()
def repo_override() -> tuple[TestClient, FakeDynamoTable]:
    table = FakeDynamoTable("raileta-b7-test")
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app), table
    finally:
        app.dependency_overrides.clear()


def test_plan_and_get_journey_round_trip_in_repo(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, table = repo_override

    plan_resp = client.post(
        "/v1/journeys/plan",
        json=_EXAMPLES["journey_plan_request_at_risk"],
        headers={"X-Request-ID": "req-b7-plan"},
    )
    assert plan_resp.status_code == 200
    planned = JourneyPlanResponse.model_validate(plan_resp.json())
    assert planned.journey_id.startswith("jr_")
    assert planned.source.type.value == "SIMULATED"
    assert "SIMULATED_INPUT" in planned.warnings
    assert len(planned.sections) >= 2
    assert planned.connection is not None

    # Verify META and PREDICTION# persisted in DynamoDB table
    assert ("JOURNEY#" + planned.journey_id, "META") in table.items
    prediction_keys = [
        sk for (pk, sk) in table.items if pk == f"JOURNEY#{planned.journey_id}" and sk.startswith("PREDICTION#")
    ]
    assert len(prediction_keys) == 1

    get_resp = client.get(f"/v1/journeys/{planned.journey_id}")
    assert get_resp.status_code == 200
    assert get_resp.json() == plan_resp.json()


def test_simulate_updates_journey_and_persists_new_prediction_run(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, table = repo_override

    # Anchor a future departure so delay escalation visibly shifts connection risk
    plan_req = json.loads(json.dumps(_EXAMPLES["journey_plan_request_at_risk"]))
    plan_req["scenario"] = {"mode": "SIMULATED", "preset_id": "clear"}
    plan_req["connection"]["departure_at"] = "2099-12-19T00:55:00Z"
    plan_req["journey_date"] = "2099-12-18"

    plan_resp = client.post("/v1/journeys/plan", json=plan_req)
    assert plan_resp.status_code == 200
    planned = JourneyPlanResponse.model_validate(plan_resp.json())

    sim_resp = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={
            "preset_id": "severe_fog",
            "delay_minutes": 180,
            "disruption_factor": 1.5,
            "simulate_stale": True,
        },
    )
    assert sim_resp.status_code == 200
    simulated = JourneyPlanResponse.model_validate(sim_resp.json())
    assert simulated.journey_id == planned.journey_id
    assert simulated.source.type.value == "SIMULATED"
    assert simulated.source.freshness.value == "STALE"
    assert "SIMULATED_INPUT" in simulated.warnings
    assert "STALE_OBSERVATION" in simulated.warnings
    assert simulated.arrival.p50 > planned.arrival.p50
    assert simulated.connection is not None
    assert simulated.connection.risk_band.value == "HIGH_RISK"

    prediction_keys = [
        sk for (pk, sk) in table.items if pk == f"JOURNEY#{planned.journey_id}" and sk.startswith("PREDICTION#")
    ]
    assert len(prediction_keys) == 2

    reloaded = client.get(f"/v1/journeys/{planned.journey_id}")
    assert reloaded.status_code == 200
    assert reloaded.json() == sim_resp.json()

    # Ephemeral What-If preview (persist=false) must NOT overwrite persisted prediction
    ephemeral_resp = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={
            "preset_id": "clear",
            "delay_minutes": 0,
            "disruption_factor": 1.0,
            "persist": False,
        },
    )
    assert ephemeral_resp.status_code == 200
    ephemeral = JourneyPlanResponse.model_validate(ephemeral_resp.json())
    assert ephemeral.arrival.p50 < simulated.arrival.p50
    after_ephemeral = client.get(f"/v1/journeys/{planned.journey_id}")
    assert after_ephemeral.status_code == 200
    assert after_ephemeral.json() == sim_resp.json()


def test_plan_live_mode_preserves_fixture_update_provenance(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override
    live_req = {
        "train_id": "12728",
        "origin_station": "HYB",
        "destination_station": "VSKP",
        "journey_date": "2026-12-18",
        "scenario": {"mode": "LIVE"},
    }
    resp = client.post("/v1/journeys/plan", json=live_req)
    assert resp.status_code == 200
    parsed = JourneyPlanResponse.model_validate(resp.json())
    assert parsed.source.type.value != "SIMULATED"


def test_get_train_updates_and_station_transfer_config(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override

    updates_resp = client.get("/v1/trains/12728/updates")
    assert updates_resp.status_code == 200
    updates = TrainUpdatesResponse.model_validate(updates_resp.json())
    assert updates.train_id == "12728"
    assert len(updates.updates) >= 1

    known_station = client.get("/v1/stations/BZA/transfer-config")
    assert known_station.status_code == 200
    known_cfg = TransferConfigResponse.model_validate(known_station.json())
    assert known_cfg.station_code == "BZA"
    assert known_cfg.transfer_source.value == "STATION_CONFIG"

    fallback_station = client.get("/v1/stations/VSKP/transfer-config?user_fallback_minutes=30")
    assert fallback_station.status_code == 200
    fallback_cfg = TransferConfigResponse.model_validate(fallback_station.json())
    assert fallback_cfg.station_code == "VSKP"
    assert fallback_cfg.minimum_transfer_minutes == 30
    assert fallback_cfg.transfer_source.value == "USER_CONFIGURED"
    assert fallback_cfg.confidence == "USER_FALLBACK"


def test_error_envelope_returned_on_422_and_404(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override

    bad_plan = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "HYB",
            "journey_date": "2026-12-18",
        },
        headers={"X-Request-ID": "req-422"},
    )
    assert bad_plan.status_code == 422
    err_422 = ErrorEnvelope.model_validate(bad_plan.json())
    assert err_422.error.code == "VALIDATION_ERROR"
    assert err_422.error.request_id == "req-422"

    missing_journey = client.get("/v1/journeys/jr_does_not_exist", headers={"X-Request-ID": "req-404"})
    assert missing_journey.status_code == 404
    err_404 = ErrorEnvelope.model_validate(missing_journey.json())
    assert err_404.error.code == "JOURNEY_NOT_FOUND"
    assert err_404.error.request_id == "req-404"

    missing_sim = client.post(
        "/v1/journeys/jr_does_not_exist/simulate",
        json=_EXAMPLES["simulate_request"],
    )
    assert missing_sim.status_code == 404
    ErrorEnvelope.model_validate(missing_sim.json())

    unknown_train = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "99999",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
        },
    )
    assert unknown_train.status_code == 404
    err_route = ErrorEnvelope.model_validate(unknown_train.json())
    assert err_route.error.code == "ROUTE_NOT_FOUND"
