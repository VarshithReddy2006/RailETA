"""B9: End-to-end integration tests with Shashank's ML/propagation and Trishank's risk/data services."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.contract import load_openapi_examples
from app.db import JourneyRepository
from app.main import app
from app.schemas import JourneyPlanResponse
from tests.test_b6_dynamodb_repo import FakeDynamoTable

_EXAMPLES = load_openapi_examples()


@pytest.fixture()
def repo_override() -> tuple[TestClient, FakeDynamoTable]:
    table = FakeDynamoTable("raileta-b9-test")
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app), table
    finally:
        app.dependency_overrides.clear()


def test_plan_uses_real_monte_carlo_propagation_and_baseline_v1(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override
    resp = client.post("/v1/journeys/plan", json=_EXAMPLES["journey_plan_request_at_risk"])
    assert resp.status_code == 200

    planned = JourneyPlanResponse.model_validate(resp.json())
    assert planned.method.value == "BASELINE"
    assert planned.model_version == "baseline-v1.0"
    assert "SECTION_SAMPLES_INDEPENDENT" in planned.warnings
    assert "SIMULATED_INPUT" in planned.warnings
    assert planned.arrival.p10 <= planned.arrival.p50 <= planned.arrival.p90
    assert len(planned.sections) > 2
    for stop in planned.sections:
        assert stop.predicted_p10 <= stop.predicted_p50 <= stop.predicted_p90


def test_live_mode_reanchors_at_observed_intermediate_station(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override
    resp = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "scenario": {"mode": "LIVE"},
        },
    )
    assert resp.status_code == 200
    planned = JourneyPlanResponse.model_validate(resp.json())
    assert planned.source.type.value == "HISTORICAL"
    kzj = next(s for s in planned.sections if s.station_code == "KZJ")
    assert kzj.delay_minutes_p50 == 5
    assert kzj.predicted_p10 == kzj.predicted_p50 == kzj.predicted_p90


def test_simulate_shifts_risk_band_and_reloads_from_repo(
    repo_override: tuple[TestClient, FakeDynamoTable],
) -> None:
    client, _ = repo_override
    req = json.loads(json.dumps(_EXAMPLES["journey_plan_request_at_risk"]))
    req["journey_date"] = "2099-12-18"
    req["connection"]["departure_at"] = "2099-12-19T03:00:00Z"
    req["scenario"] = {"mode": "SIMULATED", "preset_id": "clear"}

    plan_resp = client.post("/v1/journeys/plan", json=req)
    assert plan_resp.status_code == 200
    planned = JourneyPlanResponse.model_validate(plan_resp.json())
    assert planned.connection is not None
    assert planned.connection.risk_band.value == "SAFE"

    sim_resp = client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={"preset_id": "severe_fog", "delay_minutes": 180, "disruption_factor": 1.5},
    )
    assert sim_resp.status_code == 200
    simulated = JourneyPlanResponse.model_validate(sim_resp.json())
    assert simulated.connection is not None
    assert simulated.connection.risk_band.value == "HIGH_RISK"

    reloaded = client.get(f"/v1/journeys/{planned.journey_id}")
    assert reloaded.status_code == 200
    assert reloaded.json() == sim_resp.json()
