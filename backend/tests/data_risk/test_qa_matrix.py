"""Day 4 (T6-A) local QA matrix & demo regression tests (Owner: Trishank).

Covers end-to-end provenance preservation, freshness/stale policy, all 4 risk bands,
transfer-config fallback, alternatives provenance, deterministic demo reproducibility,
and non-PII alert formatting against the real integrated FastAPI app.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.db import JourneyRepository
from app.main import app
from app.schemas import (
    AlertThreshold,
    FreshnessStatus,
    JourneyPlanResponse,
    RiskBand,
    SourceType,
    TransferSource,
)
from app.services.alert_logic import evaluate_and_format_alert
from tests.test_b6_dynamodb_repo import FakeDynamoTable


@pytest.fixture()
def api_client() -> TestClient:
    table = FakeDynamoTable("raileta-trishank-qa-matrix")
    repo = JourneyRepository(table=table)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _base_plan_payload(
    *,
    train_id: str = "12728",
    origin: str = "HYB",
    destination: str = "VSKP",
    journey_date: str = "2099-12-18",
    departure_at: str = "2099-12-19T02:00:00Z",
    minimum_transfer_minutes: int = 25,
    mode: str = "SIMULATED",
    preset_id: str | None = "clear",
    initial_delay_minutes: int | None = None,
    simulate_stale: bool = False,
) -> dict:
    scenario: dict = {"mode": mode, "simulate_stale": simulate_stale}
    if preset_id is not None:
        scenario["preset_id"] = preset_id
    if initial_delay_minutes is not None:
        scenario["initial_delay_minutes"] = initial_delay_minutes
    return {
        "train_id": train_id,
        "origin_station": origin,
        "destination_station": destination,
        "journey_date": journey_date,
        "connection": {
            "departure_at": departure_at,
            "minimum_transfer_minutes": minimum_transfer_minutes,
            "transfer_source": "USER_CONFIGURED",
        },
        "scenario": scenario,
    }


def test_qa_provenance_never_falsely_claims_live_and_preserves_stale(api_client: TestClient) -> None:
    # Requesting LIVE mode over historical fixture must remain HISTORICAL (never fake LIVE)
    live_req = api_client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "scenario": {"mode": "LIVE"},
        },
    )
    assert live_req.status_code == 200
    live_plan = JourneyPlanResponse.model_validate(live_req.json())
    assert live_plan.source.type != SourceType.LIVE
    assert live_plan.source.type == SourceType.HISTORICAL

    # SIMULATED + simulate_stale=True stays SIMULATED and surfaces STALE warnings
    stale_req = api_client.post(
        "/v1/journeys/plan",
        json=_base_plan_payload(preset_id="winter_fog", simulate_stale=True),
    )
    assert stale_req.status_code == 200
    stale_plan = JourneyPlanResponse.model_validate(stale_req.json())
    assert stale_plan.source.type == SourceType.SIMULATED
    assert stale_plan.source.freshness == FreshnessStatus.STALE
    assert "SIMULATED_INPUT" in stale_plan.warnings
    assert "STALE_OBSERVATION" in stale_plan.warnings

    # Unknown train on /updates returns UNAVAILABLE (never fabricated status)
    unknown_updates = api_client.get("/v1/trains/NO-SUCH-999/updates")
    assert unknown_updates.status_code == 200
    assert unknown_updates.json()["freshness_status"] == FreshnessStatus.UNAVAILABLE.value
    assert unknown_updates.json()["updates"] == []

    # Tight freshness threshold flags historical update as STALE
    tight_updates = api_client.get("/v1/trains/12728/updates?freshness_threshold_minutes=1")
    assert tight_updates.status_code == 200
    assert tight_updates.json()["freshness_status"] == FreshnessStatus.STALE.value


def test_qa_all_four_risk_bands_end_to_end(api_client: TestClient) -> None:
    # 1. DEPARTED: past connection departure
    past_dep = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    departed_resp = api_client.post(
        "/v1/journeys/plan",
        json=_base_plan_payload(
            journey_date="2020-01-01",
            departure_at=past_dep,
            preset_id="clear",
        ),
    )
    assert departed_resp.status_code == 200
    departed = JourneyPlanResponse.model_validate(departed_resp.json())
    assert departed.connection is not None
    assert departed.connection.risk_band == RiskBand.DEPARTED

    # 2. SAFE: clear scenario with generous buffer
    base_resp = api_client.post(
        "/v1/journeys/plan",
        json=_base_plan_payload(departure_at="2099-12-19T03:00:00Z", preset_id="clear"),
    )
    assert base_resp.status_code == 200
    safe_plan = JourneyPlanResponse.model_validate(base_resp.json())
    assert safe_plan.connection is not None
    assert safe_plan.connection.risk_band == RiskBand.SAFE

    # 3. AT_RISK: pick departure strictly inside (P50+M, P90+M) from the predicted window
    at_risk_probe = api_client.post(
        f"/v1/journeys/{safe_plan.journey_id}/simulate",
        json={"preset_id": "winter_fog", "delay_minutes": 45, "disruption_factor": 1.3},
    )
    assert at_risk_probe.status_code == 200
    probe_plan = JourneyPlanResponse.model_validate(at_risk_probe.json())
    assert probe_plan.arrival.p50 < probe_plan.arrival.p90
    mid_between_p50_p90 = probe_plan.arrival.p50 + (probe_plan.arrival.p90 - probe_plan.arrival.p50) / 2
    at_risk_dep = (mid_between_p50_p90 + timedelta(minutes=25)).strftime("%Y-%m-%dT%H:%M:%SZ")

    at_risk_resp = api_client.post(
        "/v1/journeys/plan",
        json=_base_plan_payload(
            departure_at=at_risk_dep,
            preset_id="winter_fog",
            initial_delay_minutes=45,
        ),
    )
    assert at_risk_resp.status_code == 200
    at_risk_plan = JourneyPlanResponse.model_validate(at_risk_resp.json())
    assert at_risk_plan.connection is not None
    assert at_risk_plan.connection.risk_band in {RiskBand.AT_RISK, RiskBand.HIGH_RISK}
    assert at_risk_plan.connection.risk_band == RiskBand.AT_RISK

    # 4. HIGH_RISK: severe delay + fog pushes P50+M past departure
    high_resp = api_client.post(
        f"/v1/journeys/{at_risk_plan.journey_id}/simulate",
        json={"preset_id": "severe_fog", "delay_minutes": 240, "disruption_factor": 1.5},
    )
    assert high_resp.status_code == 200
    high_plan = JourneyPlanResponse.model_validate(high_resp.json())
    assert high_plan.connection is not None
    assert high_plan.connection.risk_band == RiskBand.HIGH_RISK


def test_qa_transfer_config_and_alternatives_provenance(api_client: TestClient) -> None:
    bza = api_client.get("/v1/stations/BZA/transfer-config")
    assert bza.status_code == 200
    assert bza.json()["transfer_source"] == TransferSource.STATION_CONFIG.value

    for code in ("VSKP", "HWH"):
        res = api_client.get(f"/v1/stations/{code}/transfer-config")
        assert res.status_code == 200
        assert res.json()["transfer_source"] == TransferSource.USER_CONFIGURED.value
        assert res.json()["confidence"] == "USER_FALLBACK"

    # Both Golden Corridors (12728 HYB->VSKP and 12302 NDLS->HWH) return sourced alternatives
    for train_id, origin, dest, dep_at in (
        ("12728", "HYB", "VSKP", "2099-12-19T02:00:00Z"),
        ("12302", "NDLS", "HWH", "2099-12-19T06:00:00Z"),
    ):
        resp = api_client.post(
            "/v1/journeys/plan",
            json=_base_plan_payload(
                train_id=train_id,
                origin=origin,
                destination=dest,
                departure_at=dep_at,
                preset_id="winter_fog",
            ),
        )
        assert resp.status_code == 200
        plan = JourneyPlanResponse.model_validate(resp.json())
        assert len(plan.alternatives) >= 1
        for alt in plan.alternatives:
            assert alt.source_name
            assert alt.retrieved_at.tzinfo == timezone.utc


def test_qa_demo_regression_reproducible_and_alert_compatible(api_client: TestClient) -> None:
    payload = _base_plan_payload(
        train_id="12728",
        origin="HYB",
        destination="VSKP",
        journey_date="2099-12-18",
        departure_at="2099-12-19T01:30:00Z",
        preset_id="winter_fog",
    )

    run1 = JourneyPlanResponse.model_validate(api_client.post("/v1/journeys/plan", json=payload).json())
    run2 = JourneyPlanResponse.model_validate(api_client.post("/v1/journeys/plan", json=payload).json())

    # Deterministic stability across two identical scripted runs
    assert run1.arrival == run2.arrival
    assert run1.connection == run2.connection
    assert [a.train_id for a in run1.alternatives] == [a.train_id for a in run2.alternatives]
    assert run1.warnings == run2.warnings
    assert run1.method == run2.method
    assert run1.model_version == run2.model_version

    # Reload via journey_id preserves exact prediction
    reloaded = api_client.get(f"/v1/journeys/{run1.journey_id}")
    assert reloaded.status_code == 200
    assert reloaded.json() == run1.model_dump(mode="json")

    # Feed live API response into alert_logic and confirm non-PII + escalation rules
    assert run1.connection is not None
    notif = evaluate_and_format_alert(run1, AlertThreshold.AT_RISK, previous_risk_band=RiskBand.SAFE)
    if run1.connection.risk_band in {RiskBand.AT_RISK, RiskBand.HIGH_RISK}:
        assert notif.should_send is True
        assert notif.subject is not None and "[SIMULATED]" in notif.subject
        assert notif.body is not None
        assert "@" not in notif.body
        assert "%" not in notif.body
        assert "chance" not in notif.body.lower()
