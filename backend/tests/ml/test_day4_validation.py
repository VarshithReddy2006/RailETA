"""Day 4 Block 6A stabilization tests: API quantile order, explanation >= 3 drivers, fallback & latency."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.db import JourneyRepository
from app.main import app
from app.schemas import JourneyPlanResponse, PredictionMethod
from tests.test_b6_dynamodb_repo import FakeDynamoTable


@pytest.fixture()
def api_client() -> TestClient:
    table = FakeDynamoTable("raileta-shashank-day4")
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("train_id", "origin", "destination"),
    [
        ("12728", "HYB", "VSKP"),
        ("12302", "NDLS", "HWH"),
        ("12740", "SC", "VSKP"),
        ("12734", "SC", "TPTY"),
        ("12759", "MAS", "HYB"),
    ],
)
def test_day4_all_canonical_routes_maintain_quantile_order_drivers_and_latency(
    api_client: TestClient,
    train_id: str,
    origin: str,
    destination: str,
) -> None:
    payload = {
        "train_id": train_id,
        "origin_station": origin,
        "destination_station": destination,
        "journey_date": "2099-12-18",
        "scenario": {"mode": "SIMULATED", "preset_id": "winter_fog"},
    }
    start = time.perf_counter()
    resp = api_client.post("/v1/journeys/plan", json=payload)
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    assert resp.status_code == 200
    assert elapsed_ms < 1000.0, f"Plan latency too high for {train_id}: {elapsed_ms:.1f}ms"

    parsed = JourneyPlanResponse.model_validate(resp.json())
    assert parsed.arrival.p10 <= parsed.arrival.p50 <= parsed.arrival.p90
    for stop in parsed.sections:
        assert stop.predicted_p10 <= stop.predicted_p50 <= stop.predicted_p90

    assert len(parsed.drivers) >= 3
    assert parsed.drivers[0].factor == "Initial Delay Anchor"
    assert any(d.factor == "Model Method & Limitations" for d in parsed.drivers)


def test_day4_clear_and_simulate_always_return_three_plus_drivers_and_fallback_works(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PREDICTOR_MODE", "LIGHTGBM")
    monkeypatch.setattr("app.api.routes.importlib.util.find_spec", lambda _name: None)

    plan_resp = api_client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2099-12-18",
            "scenario": {"mode": "SIMULATED", "preset_id": "clear"},
        },
    )
    assert plan_resp.status_code == 200
    planned = JourneyPlanResponse.model_validate(plan_resp.json())
    assert planned.method == PredictionMethod.BASELINE
    assert "LIGHTGBM_UNAVAILABLE_FALLBACK" in planned.warnings
    assert len(planned.drivers) >= 3

    sim_resp = api_client.post(
        f"/v1/journeys/{planned.journey_id}/simulate",
        json={"preset_id": "severe_fog", "delay_minutes": 65, "disruption_factor": 1.5},
    )
    assert sim_resp.status_code == 200
    simulated = JourneyPlanResponse.model_validate(sim_resp.json())
    assert simulated.arrival.p10 <= simulated.arrival.p50 <= simulated.arrival.p90
    assert len(simulated.drivers) >= 3
