"""Unit, route, and CORS tests for Admin Control Center fleet telemetry and weather broadcast."""

from __future__ import annotations

import logging

from pydantic import ValidationError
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
    RiskBand,
    ScenarioPresetId,
)
from app.services.fleet_service import (
    FleetConflictError,
    FleetNotFoundError,
    _FLEET_CACHE,
    add_custom_fleet_train,
    build_admin_fleet_response,
    build_weather_config,
    get_active_weather,
    invalidate_fleet_cache,
    resolve_custom_fleet_route,
)


def _repo() -> JourneyRepository:
    return JourneyRepository(table=InMemoryTable("test-admin-fleet"))


def test_default_fleet_builds_all_fixture_trains_with_ordered_etas() -> None:
    repo = _repo()
    fleet = build_admin_fleet_response(repo)
    validated = AdminFleetResponse.model_validate(fleet.model_dump(mode="json"))

    assert validated.summary.total_trains >= 5
    assert validated.weather.preset_id == ScenarioPresetId.CLEAR
    assert validated.weather.initial_delay_minutes == 0
    assert validated.weather.disruption_factor == 1.0
    assert validated.weather.visibility_km == 10.0
    assert validated.weather.temperature_c == 26.0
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

    # Planning without apply_corridor_weather keeps default passenger clear baseline (+0 min).
    default_plan_res = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
        },
    )
    assert default_plan_res.status_code == 200
    default_planned = JourneyPlanResponse.model_validate(default_plan_res.json())
    assert default_planned.drivers[0].impact_label == "+0 min"

    # Planning with apply_corridor_weather=True opts in to persisted corridor weather.
    plan_res = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "apply_corridor_weather": True,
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
            "Access-Control-Request-Headers": "Content-Type, X-Admin-Key",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert "DELETE" in preflight.headers["access-control-allow-methods"]
    assert "x-admin-key" in preflight.headers["access-control-allow-headers"].lower()

    delete_res = client.delete(
        "/v1/admin/fleet/trains/17603-SLIP2",
        headers={"Origin": origin},
    )
    assert delete_res.status_code == 200
    assert delete_res.headers["access-control-allow-origin"] == origin
    deleted_fleet = AdminFleetResponse.model_validate(delete_res.json())
    assert all(t.train_id != "17603-SLIP2" for t in deleted_fleet.trains)


def test_admin_key_auth_enforced_and_non_dev_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    monkeypatch.setenv("ADMIN_API_KEY", "super-secret-admin-key")

    missing = client.get("/v1/admin/fleet")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "ADMIN_AUTH_REQUIRED"

    wrong = client.get("/v1/admin/fleet", headers={"X-Admin-Key": "wrong-key"})
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "ADMIN_AUTH_INVALID"

    valid = client.get("/v1/admin/fleet", headers={"X-Admin-Key": "super-secret-admin-key"})
    assert valid.status_code == 200

    # Unset ADMIN_API_KEY + unset APP_ENV must fail closed (403)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    unset_env = client.get("/v1/admin/fleet")
    assert unset_env.status_code == 403
    assert unset_env.json()["error"]["code"] == "ADMIN_AUTH_DISABLED"

    # Unset ADMIN_API_KEY in explicit non-dev mode must reject all admin calls
    monkeypatch.setenv("APP_ENV", "production")
    disabled = client.get("/v1/admin/fleet")
    assert disabled.status_code == 403
    assert disabled.json()["error"]["code"] == "ADMIN_AUTH_DISABLED"

    # Explicit APP_ENV=dev allows local testing when ADMIN_API_KEY is unset
    monkeypatch.setenv("APP_ENV", "dev")
    assert client.get("/v1/admin/fleet").status_code == 200


def test_corrupted_weather_record_does_not_500_and_logs_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from fastapi.testclient import TestClient

    from app.api.routes import get_journey_repository
    from app.main import app

    repo = _repo()
    repo.save_corridor_weather({"preset_id": "corrupted_preset", "visibility_km": "invalid"})

    with caplog.at_level(logging.WARNING, logger="raileta.fleet"):
        cfg = get_active_weather(repo)
    assert cfg.preset_id == ScenarioPresetId.CLEAR
    assert any("Invalid corridor weather record" in rec.message for rec in caplog.records)

    client = TestClient(app)
    app_repo = get_journey_repository()
    app_repo.save_corridor_weather({"preset_id": "corrupted_preset", "initial_delay_minutes": "oops"})
    res = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "apply_corridor_weather": True,
        },
    )
    assert res.status_code == 200
    assert JourneyPlanResponse.model_validate(res.json()).scenario_source == "DEFAULT"


def test_custom_train_conflict_and_delete_status_codes() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    # Conflict against fixture train on POST & DELETE
    post_fixture = client.post(
        "/v1/admin/fleet/trains",
        json={
            "train_id": "12728",
            "train_name": "Duplicate Godavari",
            "origin_station": "HYB",
            "destination_station": "VSKP",
        },
    )
    assert post_fixture.status_code == 409
    assert post_fixture.json()["error"]["code"] == "TRAIN_CONFLICT"

    del_fixture = client.delete("/v1/admin/fleet/trains/12728")
    assert del_fixture.status_code == 409
    assert del_fixture.json()["error"]["code"] == "TRAIN_CONFLICT"

    # Delete missing custom train -> 404
    del_missing = client.delete("/v1/admin/fleet/trains/99999")
    assert del_missing.status_code == 404
    assert del_missing.json()["error"]["code"] == "TRAIN_NOT_FOUND"

    # Duplicate custom train -> 409 unless overwrite=True
    payload = {
        "train_id": "17605",
        "train_name": "Custom Express",
        "origin_station": "HYB",
        "destination_station": "TPTY",
        "scheduled_speed_kmh": 65,
    }
    first = client.post("/v1/admin/fleet/trains", json=payload)
    assert first.status_code == 200

    dup = client.post("/v1/admin/fleet/trains", json=payload)
    assert dup.status_code == 409

    overwrite = client.post("/v1/admin/fleet/trains", json={**payload, "overwrite": True})
    assert overwrite.status_code == 200


def test_custom_train_validation_and_unknown_station_422() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with pytest.raises(ValidationError):
        FleetTrainCreateRequest(
            train_id="17606",
            train_name="Bad Cutoff",
            origin_station="HYB",
            destination_station="TPTY",
            connection_cutoff_hhmm="25:99",
        )

    with pytest.raises(ValidationError):
        FleetTrainCreateRequest(
            train_id="17606",
            train_name="Single Stop",
            origin_station="HYB",
            destination_station="TPTY",
            stops=[
                FleetStopInput(
                    station_code="HYB",
                    station_name="Hyderabad",
                    lat=17.39,
                    lng=78.47,
                    scheduled_offset_minutes=0,
                )
            ],
        )

    with pytest.raises(ValidationError):
        FleetTrainCreateRequest(
            train_id="17606",
            train_name="Bad Order",
            origin_station="HYB",
            destination_station="TPTY",
            stops=[
                FleetStopInput(
                    station_code="HYB",
                    station_name="Hyderabad",
                    lat=17.39,
                    lng=78.47,
                    scheduled_offset_minutes=50,
                ),
                FleetStopInput(
                    station_code="TPTY",
                    station_name="Tirupati",
                    lat=13.62,
                    lng=79.42,
                    scheduled_offset_minutes=20,
                ),
            ],
        )

    client = TestClient(app)
    unknown = client.post(
        "/v1/admin/fleet/trains",
        json={
            "train_id": "17607",
            "train_name": "Unknown Station Exp",
            "origin_station": "HYB",
            "destination_station": "ZZZZ",
        },
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "INVALID_CUSTOM_TRAIN"


def test_custom_train_connection_cutoff_and_demo_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime as real_datetime, timezone

    class _FixedDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = real_datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)  # 19:30 IST
            return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)

    monkeypatch.setattr("app.services.fleet_service.datetime", _FixedDatetime)
    repo = _repo()
    # Early cutoff (08:05 IST < 19:30 IST) triggers +365-day demo shift + HIGH_RISK
    early_fleet = add_custom_fleet_train(
        repo,
        FleetTrainCreateRequest(
            train_id="17608",
            train_name="Tight Transfer Exp",
            origin_station="HYB",
            destination_station="BZA",
            scheduled_speed_kmh=60,
            initial_delay_minutes=45,
            connection_cutoff_hhmm="08:05",
            min_transfer_minutes=30,
        ),
    )
    early_train = next(t for t in early_fleet.trains if t.train_id == "17608")
    assert early_train.connection_is_demo is True
    assert early_train.risk_band == RiskBand.HIGH_RISK

    # Generous cutoff far after scheduled arrival yields ON_TIME / LOW_RISK
    late_fleet = add_custom_fleet_train(
        repo,
        FleetTrainCreateRequest(
            train_id="17608",
            train_name="Loose Transfer Exp",
            origin_station="HYB",
            destination_station="BZA",
            scheduled_speed_kmh=60,
            initial_delay_minutes=0,
            connection_cutoff_hhmm="23:30",
            min_transfer_minutes=15,
            overwrite=True,
        ),
    )
    late_train = next(t for t in late_fleet.trains if t.train_id == "17608")
    assert late_train.risk_band == RiskBand.SAFE


def test_weather_visibility_preset_consistency_and_fog_crawl() -> None:
    with pytest.raises(ValidationError):
        AdminWeatherUpdateRequest(preset_id=ScenarioPresetId.CLEAR, visibility_km=0.5)

    with pytest.raises(ValidationError):
        AdminWeatherUpdateRequest(preset_id=ScenarioPresetId.SEVERE_FOG, visibility_km=6.0)

    repo = _repo()
    severe = build_weather_config(AdminWeatherUpdateRequest(preset_id=ScenarioPresetId.SEVERE_FOG))
    repo.save_corridor_weather(severe.model_dump(mode="json"))
    invalidate_fleet_cache()
    fleet = build_admin_fleet_response(repo)
    rajdhani = next(t for t in fleet.trains if t.train_id == "12302")
    assert rajdhani.pace_status == PaceStatus.FOG_CRAWL


def test_fleet_cache_and_o1_custom_train_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    table = InMemoryTable("shared-stable-table")
    repo1 = JourneyRepository(table=table)
    repo2 = JourneyRepository(table=table)
    add_custom_fleet_train(
        repo1,
        FleetTrainCreateRequest(
            train_id="17609",
            train_name="Cached Lookup Exp",
            origin_station="HYB",
            destination_station="TPTY",
        ),
    )
    invalidate_fleet_cache()
    first = build_admin_fleet_response(repo1)

    # Ensure a fresh JourneyRepository wrapper over the same table hits the bounded cache
    def _fail_if_recomputed(*_args, **_kwargs):
        raise AssertionError("Expected fleet response to be served from bounded TTL cache")

    monkeypatch.setattr("app.services.fleet_service._evaluate_fleet_train", _fail_if_recomputed)
    second = build_admin_fleet_response(repo2)
    assert len(second.trains) == len(first.trains)
    assert len(_FLEET_CACHE) == 1

    # Verify cache key includes weather fields beyond preset_id/delay/updated_at
    monkeypatch.undo()
    fixed_ts = first.weather.updated_at.isoformat()
    repo1.save_corridor_weather(
        {
            "preset_id": "winter_fog",
            "initial_delay_minutes": 25,
            "disruption_factor": 1.2,
            "simulate_stale": False,
            "weather_summary": "Winter Fog",
            "visibility_km": 1.4,
            "temperature_c": 16.0,
            "updated_at": fixed_ts,
        }
    )
    build_admin_fleet_response(repo1)
    assert len(_FLEET_CACHE) == 2

    # Changing simulate_stale/visibility_km/temperature_c even with identical updated_at creates a new key
    repo1.save_corridor_weather(
        {
            "preset_id": "winter_fog",
            "initial_delay_minutes": 25,
            "disruption_factor": 1.2,
            "simulate_stale": True,
            "weather_summary": "Winter Fog Stale",
            "visibility_km": 1.1,
            "temperature_c": 12.0,
            "updated_at": fixed_ts,
        }
    )
    build_admin_fleet_response(repo1)
    assert len(_FLEET_CACHE) == 3

    # Verify bounded cache caps at <= 8 entries instead of clearing all entries on miss
    for idx in range(10):
        repo_x = JourneyRepository(table=InMemoryTable(f"bounded-table-{idx}"))
        build_admin_fleet_response(repo_x)
    assert len(_FLEET_CACHE) <= 8

    # Verify resolve_custom_fleet_route uses get_custom_fleet_train (O(1)) not list_custom_fleet_trains
    def _fail_list():
        raise AssertionError("Expected O(1) get_custom_fleet_train instead of list scan")

    monkeypatch.setattr(repo1, "list_custom_fleet_trains", _fail_list)
    route = resolve_custom_fleet_route(repo1, "17609", "HYB", "TPTY", first.weather.updated_at.date())
    assert route is not None
    assert route["train_id"] == "17609"


def test_passenger_weather_opt_in_and_explicit_scenario_priority() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    update = client.post(
        "/v1/admin/weather",
        json={"preset_id": "severe_fog", "initial_delay_minutes": 50, "disruption_factor": 1.6},
    )
    assert update.status_code == 200

    # Without apply_corridor_weather flag -> uses default baseline (+0 min)
    without_flag = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
        },
    )
    assert without_flag.status_code == 200
    without_parsed = JourneyPlanResponse.model_validate(without_flag.json())
    assert without_parsed.drivers[0].impact_label == "+0 min"
    assert without_parsed.scenario_source == "DEFAULT"

    # With apply_corridor_weather=True and no scenario -> uses persisted Admin weather (+50 min)
    with_flag = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "apply_corridor_weather": True,
        },
    )
    assert with_flag.status_code == 200
    with_parsed = JourneyPlanResponse.model_validate(with_flag.json())
    assert with_parsed.drivers[0].impact_label == "+50 min"
    assert with_parsed.scenario_source == "ADMIN_BROADCAST"

    # Explicit scenario takes priority even if apply_corridor_weather=True
    explicit = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-18",
            "apply_corridor_weather": True,
            "scenario": {"mode": "SIMULATED", "preset_id": "clear", "initial_delay_minutes": 12},
        },
    )
    assert explicit.status_code == 200
    explicit_parsed = JourneyPlanResponse.model_validate(explicit.json())
    assert explicit_parsed.drivers[0].impact_label == "+12 min"
    assert explicit_parsed.scenario_source == "USER"


def test_no_saved_weather_with_apply_flag_matches_default_and_sets_scenario_source() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    base_payload = {
        "train_id": "12728",
        "origin_station": "HYB",
        "destination_station": "VSKP",
        "journey_date": "2026-12-18",
    }
    res_without = client.post("/v1/journeys/plan", json=base_payload)
    res_with = client.post("/v1/journeys/plan", json={**base_payload, "apply_corridor_weather": True})
    assert res_without.status_code == 200
    assert res_with.status_code == 200

    p_without = JourneyPlanResponse.model_validate(res_without.json())
    p_with = JourneyPlanResponse.model_validate(res_with.json())
    assert p_without.scenario_source == "DEFAULT"
    assert p_with.scenario_source == "DEFAULT"
    assert p_with.arrival == p_without.arrival
    assert p_with.drivers[0].impact_label == p_without.drivers[0].impact_label == "+0 min"


def test_repeated_delete_uses_atomic_condition_and_returns_404_on_second_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.api.routes import get_journey_repository
    from app.main import app

    client = TestClient(app)
    created = client.post(
        "/v1/admin/fleet/trains",
        json={
            "train_id": "17610",
            "train_name": "Atomic Delete Exp",
            "origin_station": "HYB",
            "destination_station": "TPTY",
        },
    )
    assert created.status_code == 200

    # Ensure delete_custom_fleet_train does not call get_custom_fleet_train first
    repo = get_journey_repository()
    monkeypatch.setattr(
        repo,
        "get_custom_fleet_train",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Should use single conditional delete")),
    )

    first_del = client.delete("/v1/admin/fleet/trains/17610")
    assert first_del.status_code == 200

    second_del = client.delete("/v1/admin/fleet/trains/17610")
    assert second_del.status_code == 404
    assert second_del.json()["error"]["code"] == "TRAIN_NOT_FOUND"


def test_admin_delete_and_create_exception_order_locked() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    # Lock invariant: FleetConflictError & FleetNotFoundError subclass ValueError,
    # yet HTTP routes map them to 409/404 instead of 422.
    assert issubclass(FleetConflictError, ValueError)
    assert issubclass(FleetNotFoundError, ValueError)

    client = TestClient(app)
    assert client.delete("/v1/admin/fleet/trains/12728").status_code == 409
    assert client.delete("/v1/admin/fleet/trains/88888").status_code == 404


def test_admin_audit_log_and_per_ip_rate_limit(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    secret = "audit-secret-key-987"
    monkeypatch.setenv("ADMIN_API_KEY", secret)

    with caplog.at_level(logging.INFO, logger="raileta.admin"):
        ok_resp = client.post(
            "/v1/admin/weather",
            headers={"X-Admin-Key": secret, "X-Request-ID": "req-audit-check"},
            json={"preset_id": "clear", "initial_delay_minutes": 0},
        )
    assert ok_resp.status_code == 200
    audit_lines = [r.message for r in caplog.records if "admin_audit" in r.message]
    assert len(audit_lines) == 1
    line = audit_lines[0]
    assert "request_id=req-audit-check" in line
    assert "route=/v1/admin/weather" in line
    assert "auth_outcome=authenticated" in line
    assert "key_hash" not in line
    assert secret not in line

    # 5 invalid attempts -> 403, 6th invalid attempt triggers per-IP 429 rate limit
    for _ in range(5):
        resp = client.get("/v1/admin/fleet", headers={"X-Admin-Key": "bad-key"})
        assert resp.status_code == 403

    limited = client.get("/v1/admin/fleet", headers={"X-Admin-Key": "bad-key"})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "ADMIN_RATE_LIMITED"

    # A valid key must STILL succeed even while the IP is over the failed-attempt limit
    valid_after_failures = client.get("/v1/admin/fleet", headers={"X-Admin-Key": secret})
    assert valid_after_failures.status_code == 200


