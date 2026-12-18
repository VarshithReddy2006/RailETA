"""Unit, route, and CORS tests for Admin Control Center fleet telemetry and weather broadcast."""

from __future__ import annotations

import pytest

from app.db import JourneyRepository
from app.db.memory_table import InMemoryTable
from app.schemas import (
    AdminFleetResponse,
    AdminWeatherConfig,
    AdminWeatherUpdateRequest,
    FleetStopInput,
    FleetTrainCreateRequest,
    JourneyPlanResponse,
    PaceStatus,
    ScenarioPresetId,
)
from app.services.fleet_service import (
    add_custom_fleet_train,
    build_admin_fleet_response,
    build_weather_config,
    get_active_weather,
)


def _repo() -> JourneyRepository:
    return JourneyRepository(table=InMemoryTable("test-admin-fleet"))


def test_default_fleet_builds_all_fixture_trains_with_ordered_etas() -> None:
    repo = _repo()
    fleet = build_admin_fleet_response(repo)
    validated = AdminFleetResponse.model_validate(fleet.model_dump(mode="json"))

    assert validated.summary.total_trains >= 5
    assert validated.weather.preset_id == ScenarioPresetId.SEVERE_FOG
    assert any(t.train_id == "12302" for t in validated.trains)
    for train in validated.trains:
        assert train.eta_p10 <= train.eta_p50 <= train.eta_p90
        assert train.speed_kmh > 0
        assert len(train.drivers) >= 3
        assert len(train.sections) >= 2


def test_weather_broadcast_updates_speed_and_persists_in_repo() -> None:
    repo = _repo()
    clear_cfg = build_weather_config(
        AdminWeatherUpdateRequest(
            preset_id=ScenarioPresetId.CLEAR,
            initial_delay_minutes=0,
        )
    )
    repo.save_corridor_weather(clear_cfg.model_dump(mode="json"))
    reloaded = get_active_weather(repo)
    assert reloaded.preset_id == ScenarioPresetId.CLEAR

    clear_fleet = build_admin_fleet_response(repo)
    t12302_clear = next(t for t in clear_fleet.trains if t.train_id == "12302")
    assert t12302_clear.pace_status in (PaceStatus.FAST, PaceStatus.NORMAL)

    fog_cfg = build_weather_config(
        AdminWeatherUpdateRequest(
            preset_id=ScenarioPresetId.SEVERE_FOG,
            initial_delay_minutes=45,
        )
    )
    repo.save_corridor_weather(fog_cfg.model_dump(mode="json"))
    fog_fleet = build_admin_fleet_response(repo)
    t12302_fog = next(t for t in fog_fleet.trains if t.train_id == "12302")
    assert t12302_fog.pace_status == PaceStatus.FOG_CRAWL
    assert t12302_fog.speed_kmh < t12302_clear.speed_kmh


def test_add_and_delete_custom_fleet_train() -> None:
    repo = _repo()
    req = FleetTrainCreateRequest(
        train_id="17603-Slip2",
        train_name="Kacheguda-Vasco Express",
        origin_station="KCG",
        destination_station="VSG",
        scheduled_speed_kmh=62,
        initial_delay_minutes=15,
        starting_progress_pct=25.0,
        stops=[
            FleetStopInput(
                station_code="KCG",
                station_name="Kacheguda",
                lat=17.376,
                lng=78.497,
                scheduled_departure_hhmm="21:00",
                day_offset=0,
            ),
            FleetStopInput(
                station_code="VSG",
                station_name="Vasco Da Gama",
                lat=15.399,
                lng=73.812,
                scheduled_arrival_hhmm="15:00",
                day_offset=1,
            ),
        ],
    )
    updated = add_custom_fleet_train(repo, req)
    custom = next((t for t in updated.trains if t.train_id == "17603-SLIP2"), None)
    assert custom is not None
    assert custom.is_custom is True
    assert custom.progress_pct == 25.0

    repo.delete_custom_fleet_train("17603-SLIP2")
    after_delete = build_admin_fleet_response(repo)
    assert all(t.train_id != "17603-SLIP2" for t in after_delete.trains)


def test_custom_train_without_explicit_stops_uses_real_station_coords() -> None:
    repo = _repo()
    req = FleetTrainCreateRequest(
        train_id="11301",
        train_name="Udyan Express",
        origin_station="CSMT",
        destination_station="SBC",
        scheduled_speed_kmh=65,
        initial_delay_minutes=10,
        starting_progress_pct=40.0,
    )
    fleet = add_custom_fleet_train(repo, req)
    added = next(t for t in fleet.trains if t.train_id == "11301")
    assert added.sections[0].lat == 18.9398
    assert added.sections[-1].lat == 12.9781


def test_admin_and_passenger_http_routes_integration() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.admin_routes import admin_router
    from app.api.routes import get_journey_repository, router

    repo = _repo()
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.include_router(admin_router)
    test_app.dependency_overrides[get_journey_repository] = lambda: repo
    client = TestClient(test_app)

    # 1. Admin broadcasts Severe Fog
    wx_resp = client.post(
        "/v1/admin/weather",
        json={"preset_id": "severe_fog", "initial_delay_minutes": 50},
    )
    assert wx_resp.status_code == 200
    assert wx_resp.json()["weather"]["preset_id"] == "severe_fog"

    # 2. Admin adds custom train (without stops list)
    add_resp = client.post(
        "/v1/admin/fleet/trains",
        json={
            "train_id": "17603-SLIP2",
            "train_name": "Kacheguda-Vasco Slip",
            "origin_station": "KCG",
            "destination_station": "VSG",
            "scheduled_speed_kmh": 62,
            "initial_delay_minutes": 20,
            "starting_progress_pct": 30.0,
        },
    )
    assert add_resp.status_code == 200
    assert any(t["train_id"] == "17603-SLIP2" for t in add_resp.json()["trains"])

    # 3. Passenger plans a journey on the Admin-added custom train, inheriting Admin weather
    plan_resp = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "17603-SLIP2",
            "origin_station": "KCG",
            "destination_station": "VSG",
            "journey_date": "2026-12-18",
        },
    )
    assert plan_resp.status_code == 200
    body = plan_resp.json()
    assert body["origin_station"] == "KCG"
    assert body["destination_station"] == "VSG"
    assert body["arrival"]["p10"] <= body["arrival"]["p50"] <= body["arrival"]["p90"]

    # 4. Delete custom train
    del_resp = client.delete("/v1/admin/fleet/trains/17603-SLIP2")
    assert del_resp.status_code == 200
    assert all(t["train_id"] != "17603-SLIP2" for t in del_resp.json()["trains"])


def test_admin_routes_and_delete_cors_preflight() -> None:
    pytest.importorskip("mangum")
    from fastapi.testclient import TestClient

    from app.main import allowed_origin, app

    client = TestClient(app)
    origin = allowed_origin()

    fleet_res = client.get("/v1/admin/fleet", headers={"Origin": origin})
    assert fleet_res.status_code == 200
    assert fleet_res.headers["access-control-allow-origin"] == origin
    AdminFleetResponse.model_validate(fleet_res.json())

    weather_res = client.get("/v1/admin/weather")
    assert weather_res.status_code == 200
    AdminWeatherConfig.model_validate(weather_res.json())

    update_res = client.post(
        "/v1/admin/weather",
        json={
            "preset_id": "winter_fog",
            "initial_delay_minutes": 40,
            "disruption_factor": 1.3,
            "simulate_stale": False,
        },
    )
    assert update_res.status_code == 200
    updated_fleet = AdminFleetResponse.model_validate(update_res.json())
    assert updated_fleet.weather.preset_id == ScenarioPresetId.WINTER_FOG
    assert updated_fleet.weather.initial_delay_minutes == 40

    # Planning without an explicit scenario should inherit persisted corridor weather.
    plan_res = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
        },
    )
    assert plan_res.status_code == 200
    planned = JourneyPlanResponse.model_validate(plan_res.json())
    assert planned.drivers[0].impact_label == "+40 min"

    create_res = client.post(
        "/v1/admin/fleet/trains",
        json={
            "train_id": "17603-SLIP2",
            "train_name": "Kacheguda-Vasco Express",
            "origin_station": "KCG",
            "destination_station": "VSG",
            "scheduled_speed_kmh": 62,
            "initial_delay_minutes": 15,
            "starting_progress_pct": 25.0,
        },
    )
    assert create_res.status_code == 200
    created_fleet = AdminFleetResponse.model_validate(create_res.json())
    assert any(t.train_id == "17603-SLIP2" for t in created_fleet.trains)

    preflight = client.options(
        "/v1/admin/fleet/trains/17603-SLIP2",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert "DELETE" in preflight.headers["access-control-allow-methods"]

    delete_res = client.delete(
        "/v1/admin/fleet/trains/17603-SLIP2",
        headers={"Origin": origin},
    )
    assert delete_res.status_code == 200
    assert delete_res.headers["access-control-allow-origin"] == origin
    deleted_fleet = AdminFleetResponse.model_validate(delete_res.json())
    assert all(t.train_id != "17603-SLIP2" for t in deleted_fleet.trains)

