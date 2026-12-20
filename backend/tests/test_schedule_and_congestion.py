"""Tests for 24h National Schedule Engine, 25-Zone Open-Meteo Grid, Congestion, and Check-ins."""

from __future__ import annotations

from datetime import date, datetime, timezone
import time

from fastapi.testclient import TestClient
import pytest

from app.db import JourneyRepository
from app.db.memory_table import InMemoryTable
from app.main import app
from app.schemas import (
    FleetTrainStatus,
    HourlyScheduleResponse,
    JourneyCompareResponse,
    JourneyPlanResponse,
    NationalFleetResponse,
    ScenarioPresetId,
    TrainCheckinResponse,
    WeatherGridResponse,
)
from app.services.congestion_service import analyze_fleet_congestion
from app.services.data_provider import IST_OFFSET, get_route_for_journey
from app.services.geo_weather_service import (
    INDIA_RAIL_WEATHER_GRID,
    build_fallback_weather_grid,
    invalidate_weather_grid_cache,
    resolve_zone_for_coords,
    sync_weather_grid_live,
)
from app.services.schedule_engine import (
    compute_hourly_schedule,
    evaluate_active_national_trains,
    get_schedule_index,
)


def _repo() -> JourneyRepository:
    return JourneyRepository(table=InMemoryTable("test-national-schedule"))


def test_weekday_masks_and_24h_schedule_rollover() -> None:
    idx = get_schedule_index()
    assert len(idx.trains) >= 5000

    mon_morning = datetime(2026, 12, 21, 8, 30, tzinfo=IST_OFFSET)  # Monday
    tue_morning = datetime(2026, 12, 22, 8, 30, tzinfo=IST_OFFSET)  # Tuesday

    t0 = time.perf_counter()
    mon = compute_hourly_schedule(mon_morning)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 1500.0  # Fast in-memory index pass over all 5,197 trains

    tue = compute_hourly_schedule(tue_morning)
    assert mon["weekday"] == "Mon"
    assert tue["weekday"] == "Tue"
    assert len(mon["buckets"]) == 24
    assert sum(b.departing_count for b in mon["buckets"]) == mon["scheduled_today_count"]

    mon_ids = {s.train.train_id for s in mon["active_snapshots"]}
    tue_ids = {s.train.train_id for s in tue["active_snapshots"]}
    # Non-daily trains differ between Monday and Tuesday while daily trains stay active
    assert mon_ids != tue_ids
    # Multi-day overnight carry-over runs must exist (departure_date_offset >= 1)
    assert any(s.departure_date_offset >= 1 for s in mon["active_snapshots"])


def test_national_train_fallback_plans_any_india_route() -> None:
    # Pick a train from indian_trains.json that is NOT in routes.json (e.g. 11301 CSMT->SBC or 12137)
    idx = get_schedule_index()
    sample = next(t for t in idx.trains if t.train_id not in {"12728", "12302", "12734", "12759"} and len(t.stops) >= 3)
    route = get_route_for_journey(
        sample.train_id,
        sample.origin_station,
        sample.destination_station,
        date(2026, 12, 21),
    )
    assert route["train_id"] == sample.train_id
    assert len(route["stops"]) == len(sample.stops)
    assert len(route["sections"]) == len(sample.stops) - 1


def test_25_zone_open_meteo_grid_sync_and_spatial_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_weather_grid_cache()
    repo = _repo()

    fake_items = []
    for n in INDIA_RAIL_WEATHER_GRID:
        # Simulate thick fog near North stations (lat >= 24) and clear South
        is_north = n.lat >= 24.0
        fake_items.append(
            {
                "current": {
                    "temperature_2m": 11.0 if is_north else 28.0,
                    "weather_code": 45 if is_north else 0,
                    "visibility": 500.0 if is_north else 10000.0,
                    "precipitation": 0.0,
                }
            }
        )

    monkeypatch.setattr(
        "app.services.geo_weather_service._fetch_open_meteo_batch",
        lambda _nodes: fake_items,
    )
    snap = sync_weather_grid_live(repo)
    assert snap.source == "OPEN_METEO_LIVE"
    assert len(snap.zones) == 25

    kanpur_zone = resolve_zone_for_coords(snap, 26.45, 80.35)
    assert kanpur_zone.zone_id == "CNB"
    assert kanpur_zone.preset_id == ScenarioPresetId.SEVERE_FOG

    hyd_zone = resolve_zone_for_coords(snap, 17.39, 78.47)
    assert hyd_zone.zone_id == "HYB"
    assert hyd_zone.preset_id == ScenarioPresetId.CLEAR


def test_congestion_analyzer_flags_overlapping_headways() -> None:
    ref_ist = datetime(2026, 12, 21, 9, 0, tzinfo=IST_OFFSET)
    sched = compute_hourly_schedule(ref_ist)
    grid = build_fallback_weather_grid()

    evals, hotspots = analyze_fleet_congestion(
        sched["active_snapshots"],
        ref_ist=ref_ist,
        grid=grid,
        headway_threshold_minutes=12,
    )
    assert len(evals) == len(sched["active_snapshots"])
    for hs in hotspots:
        assert hs.overlapping_trains >= 2
        assert hs.min_headway_minutes <= 12
        assert hs.cascade_delay_minutes >= 6


def test_admin_schedule_weather_grid_and_national_fleet_http() -> None:
    client = TestClient(app)

    hourly = client.get("/v1/admin/schedule/hourly?sim_time_iso=2026-12-21T08:30:00%2B05:30")
    assert hourly.status_code == 200
    parsed_h = HourlyScheduleResponse.model_validate(hourly.json())
    assert parsed_h.weekday == "Mon"
    assert len(parsed_h.buckets) == 24

    grid_res = client.get("/v1/admin/weather/grid")
    assert grid_res.status_code == 200
    parsed_g = WeatherGridResponse.model_validate(grid_res.json())
    assert len(parsed_g.zones) == 25

    nat_res = client.get(
        "/v1/admin/fleet/national?sim_time_iso=2026-12-21T08:30:00%2B05:30&limit=60"
    )
    assert nat_res.status_code == 200
    parsed_nat = NationalFleetResponse.model_validate(nat_res.json())
    assert 1 <= len(parsed_nat.trains) <= 60
    assert parsed_nat.summary.total_timetable_trains >= 5000


def test_privacy_safe_gps_checkin_snaps_to_station_and_affects_plan() -> None:
    client = TestClient(app)

    # Near Hyderabad (17.3924, 78.4673) for train 12728
    chk = client.post(
        "/v1/trains/12728/checkins",
        json={"lat": 17.395, "lng": 78.470, "reported_delay_minutes": 28},
    )
    assert chk.status_code == 200
    parsed_chk = TrainCheckinResponse.model_validate(chk.json())
    assert parsed_chk.snapped_station_code == "HYB"
    assert parsed_chk.reported_delay_minutes == 28

    # Ensure raw lat/lng were NOT stored in DynamoDB/memory table
    from app.api.routes import get_journey_repository

    repo = get_journey_repository()
    stored = repo.get_latest_train_checkin("12728")
    assert stored is not None
    assert "lat" not in stored and "lng" not in stored
    assert stored["station_code"] == "HYB"

    # Subsequent passenger plan without explicit scenario picks up the check-in delay
    plan = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12728",
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-21",
            "apply_corridor_weather": True,
        },
    )
    assert plan.status_code == 200
    parsed_plan = JourneyPlanResponse.model_validate(plan.json())
    assert parsed_plan.drivers[0].impact_label == "+28 min"


def test_passenger_northern_fog_route_auto_applies_geo_weather() -> None:
    client = TestClient(app)
    # 12302 NDLS -> HWH traverses CNB/PRYJ North fog nodes -> GEO_WEATHER with delay > 0
    plan = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12302",
            "origin_station": "NDLS",
            "destination_station": "HWH",
            "journey_date": "2026-12-21",
            "apply_corridor_weather": True,
        },
    )
    assert plan.status_code == 200
    parsed = JourneyPlanResponse.model_validate(plan.json())
    assert parsed.scenario_source == "GEO_WEATHER"
    assert not parsed.drivers[0].impact_label.startswith("+0 ")


def test_time_based_train_spawn_and_removal_lifecycle() -> None:
    # Pick a daily train whose start/end falls clearly within a single day (06:00..22:00)
    idx = get_schedule_index()
    sample = next(
        t
        for t in idx.trains
        if t.days_mask == "1111111" and t.start_min >= 360 and t.end_min <= 1260 and len(t.stops) >= 3
    )

    dep_h, dep_m = divmod(sample.start_min + 2, 60)
    end_h, end_m = divmod(sample.end_min + 5, 60)

    at_departure = datetime(2026, 12, 21, dep_h, dep_m, tzinfo=IST_OFFSET)
    snaps_dep, events_dep = evaluate_active_national_trains(at_departure, lifecycle_window_minutes=15)
    assert any(s.train.train_id == sample.train_id and s.is_newly_departed for s in snaps_dep)
    assert any(e.train_id == sample.train_id and e.event == "SPAWNED" for e in events_dep)

    after_arrival = datetime(2026, 12, 21, end_h, end_m, tzinfo=IST_OFFSET)
    snaps_arr, events_arr = evaluate_active_national_trains(after_arrival, lifecycle_window_minutes=15)
    assert all(s.train.train_id != sample.train_id for s in snaps_arr)
    assert any(e.train_id == sample.train_id and e.event == "COMPLETED" for e in events_arr)

    # Full stop-by-stop national detail endpoint matches national fleet telemetry for active trains
    client = TestClient(app)
    sim_iso = dep_dt_iso = at_departure.isoformat()
    nat = client.get("/v1/admin/fleet/national", params={"sim_time_iso": sim_iso, "search": sample.train_id})
    assert nat.status_code == 200
    nat_items = [t for t in nat.json()["trains"] if t["train_id"] == sample.train_id]
    assert len(nat_items) == 1

    detail = client.get(f"/v1/admin/fleet/national/{sample.train_id}", params={"sim_time_iso": dep_dt_iso})
    assert detail.status_code == 200
    parsed = FleetTrainStatus.model_validate(detail.json())
    assert parsed.train_id == sample.train_id
    assert len(parsed.sections) == len(sample.stops)
    assert parsed.speed_kmh == nat_items[0]["speed_kmh"]
    assert parsed.delay_minutes_p50 == nat_items[0]["delay_minutes_p50"]
    assert parsed.pace_status.value == nat_items[0]["pace_status"]
    assert parsed.risk_band.value == nat_items[0]["risk_band"]


def test_compare_corridor_trains_and_section_crossing_weather() -> None:
    client = TestClient(app)

    # 1. Corridor compare across both North (NDLS -> HWH) and South (SBC -> HYB) corridors
    north_res = client.post(
        "/v1/journeys/compare",
        json={
            "origin_station": "NDLS",
            "destination_station": "HWH",
            "journey_date": "2026-12-21",
            "limit": 6,
        },
    )
    assert north_res.status_code == 200
    parsed_north = JourneyCompareResponse.model_validate(north_res.json())
    assert len(parsed_north.trains) >= 1
    assert parsed_north.trains[0].is_best_pick is True
    # Sorted by runs_on_date then ascending fog_exposure_score
    scores = [t.fog_exposure_score for t in parsed_north.trains if t.runs_on_date]
    assert scores == sorted(scores)

    south_res = client.post(
        "/v1/journeys/compare",
        json={
            "origin_station": "HYB",
            "destination_station": "SBC",
            "journey_date": "2026-12-21",
            "limit": 6,
        },
    )
    assert south_res.status_code == 200
    parsed_south = JourneyCompareResponse.model_validate(south_res.json())
    assert len(parsed_south.trains) >= 1
    assert parsed_south.trains[0].is_best_pick is True

    # Selected train (12728) stays pinned in comparison results even with a small limit
    pinned_res = client.post(
        "/v1/journeys/compare",
        json={
            "origin_station": "HYB",
            "destination_station": "VSKP",
            "journey_date": "2026-12-21",
            "limit": 4,
            "selected_train_id": "12728",
        },
    )
    assert pinned_res.status_code == 200
    parsed_pinned = JourneyCompareResponse.model_validate(pinned_res.json())
    assert len(parsed_pinned.trains) <= 4
    assert any(t.train_id == "12728" for t in parsed_pinned.trains)
    pinned_scores = [t.fog_exposure_score for t in parsed_pinned.trains if t.runs_on_date]
    assert pinned_scores == sorted(pinned_scores)

    # 2. plan_journey enriches sections with crossing-hour visibility/humidity/fog_level
    plan = client.post(
        "/v1/journeys/plan",
        json={
            "train_id": "12302",
            "origin_station": "NDLS",
            "destination_station": "HWH",
            "journey_date": "2026-12-21",
            "apply_corridor_weather": True,
        },
    )
    assert plan.status_code == 200
    parsed_plan = JourneyPlanResponse.model_validate(plan.json())
    assert all(s.visibility_km is not None for s in parsed_plan.sections)
    assert all(s.humidity_pct is not None for s in parsed_plan.sections)
    assert all(s.crossing_time_ist for s in parsed_plan.sections)
    assert any(s.fog_level in ("DENSE_FOG", "MIST_RISK") for s in parsed_plan.sections)


def test_alternatives_fallback_uses_national_schedule_for_non_fixture_station() -> None:
    from app.schemas import ArrivalQuantiles
    from app.services.alternatives import get_alternatives

    anchor = datetime(2026, 12, 21, 8, 0, tzinfo=IST_OFFSET)
    arrival = ArrivalQuantiles(
        p10=anchor,
        p50=anchor,
        p90=anchor,
        scheduled_at=anchor,
    )
    # SBC is not in static timetable_alternatives.json -> falls back to 5,197-train index
    alts = get_alternatives(
        arrival=arrival,
        destination_station="SBC",
        minimum_transfer_minutes=20,
        now=anchor,
        anchor_date=date(2026, 12, 21),
    )
    assert len(alts) >= 1
    assert all("5,197" in a.source_name for a in alts)


def test_checkin_reanchors_at_intermediate_station_in_auto_and_live_modes() -> None:
    from app.api.routes import get_journey_repository
    from app.main import app
    from app.schemas import FreshnessStatus, SourceType
    from tests.test_b6_dynamodb_repo import FakeDynamoTable

    repo = JourneyRepository(table=FakeDynamoTable("raileta-sync-checkin"))
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        client = TestClient(app)

        # Pick a national train outside sample_updates.json with >= 4 stops
        idx = get_schedule_index()
        sample = next(
            t
            for t in idx.trains
            if t.train_id not in {"12728", "12302", "12734", "12759", "12740"}
            and len(t.stops) >= 4
        )
        mid_stop = sample.stops[1]

        chk = client.post(
            f"/v1/trains/{sample.train_id}/checkins",
            json={"station_code": mid_stop.station_code, "reported_delay_minutes": 22},
        )
        assert chk.status_code == 200

        # 1. Auto corridor mode re-anchors at checked-in intermediate station with PASSENGER_REPORTED_ANCHOR
        auto_resp = client.post(
            "/v1/journeys/plan",
            json={
                "train_id": sample.train_id,
                "origin_station": sample.origin_station,
                "destination_station": sample.destination_station,
                "journey_date": "2026-12-21",
                "apply_corridor_weather": True,
            },
        )
        assert auto_resp.status_code == 200
        auto_plan = JourneyPlanResponse.model_validate(auto_resp.json())
        assert mid_stop.station_code in auto_plan.drivers[0].description
        assert "PASSENGER_REPORTED_ANCHOR" in auto_plan.warnings
        mid_section = next(s for s in auto_plan.sections if s.station_code == mid_stop.station_code)
        assert mid_section.predicted_p10 == mid_section.predicted_p50 == mid_section.predicted_p90

        # 2. Explicit LIVE mode uses CROWDSOURCED provenance (never LIVE) + PASSENGER_REPORTED_ANCHOR warning
        live_resp = client.post(
            "/v1/journeys/plan",
            json={
                "train_id": sample.train_id,
                "origin_station": sample.origin_station,
                "destination_station": sample.destination_station,
                "journey_date": "2026-12-21",
                "scenario": {"mode": "LIVE"},
            },
        )
        assert live_resp.status_code == 200
        live_plan = JourneyPlanResponse.model_validate(live_resp.json())
        assert live_plan.source.type == SourceType.CROWDSOURCED
        assert live_plan.source.freshness == FreshnessStatus.FRESH
        assert "PASSENGER_REPORTED_ANCHOR" in live_plan.warnings
        assert mid_stop.station_code in live_plan.drivers[0].description
        live_mid = next(s for s in live_plan.sections if s.station_code == mid_stop.station_code)
        assert live_mid.delay_minutes_p50 == 22
        assert live_mid.predicted_p10 == live_mid.predicted_p50 == live_mid.predicted_p90
    finally:
        app.dependency_overrides.clear()


def test_checkin_clamps_delay_and_ignores_stale_over_90_minutes() -> None:
    from datetime import timedelta
    from app.api.routes import _checkin_to_live_update, get_journey_repository
    from app.main import app
    from tests.test_b6_dynamodb_repo import FakeDynamoTable

    repo = JourneyRepository(table=FakeDynamoTable("raileta-checkin-bounds"))
    now_utc = datetime.now(timezone.utc)

    # Delay > 720 clamps to 720, negative clamps to 0
    over = _checkin_to_live_update(
        "12728",
        {"station_code": "HYB", "observed_at": (now_utc - timedelta(minutes=10)).isoformat(), "delay_minutes": 9999},
        retrieved_at=now_utc,
    )
    assert over is not None and over.delay_minutes == 720

    under = _checkin_to_live_update(
        "12728",
        {"station_code": "HYB", "observed_at": (now_utc - timedelta(minutes=10)).isoformat(), "delay_minutes": -50},
        retrieved_at=now_utc,
    )
    assert under is not None and under.delay_minutes == 0

    # Check-in older than 90 minutes is ignored
    stale = _checkin_to_live_update(
        "12728",
        {"station_code": "HYB", "observed_at": (now_utc - timedelta(minutes=95)).isoformat(), "delay_minutes": 45},
        retrieved_at=now_utc,
    )
    assert stale is None

    # Save stale > 90 min check-in in repo -> plan_journey ignores it (stays DEFAULT +0 min)
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        repo.save_train_checkin(
            "12728",
            now_utc - timedelta(minutes=95),
            {"train_id": "12728", "station_code": "BZA", "delay_minutes": 60, "observed_at": (now_utc - timedelta(minutes=95)).isoformat()},
        )
        client = TestClient(app)
        res = client.post(
            "/v1/journeys/plan",
            json={
                "train_id": "12728",
                "origin_station": "HYB",
                "destination_station": "VSKP",
                "journey_date": "2026-12-21",
                "apply_corridor_weather": True,
            },
        )
        assert res.status_code == 200
        plan = JourneyPlanResponse.model_validate(res.json())
        assert "PASSENGER_REPORTED_ANCHOR" not in plan.warnings
        assert plan.drivers[0].impact_label == "+0 min"
    finally:
        app.dependency_overrides.clear()


def test_live_schedule_clock_anchor_resolves_mid_journey_and_skips_future() -> None:
    from datetime import timedelta
    from app.services.schedule_engine import resolve_live_schedule_anchor

    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 21))
    stops = route["stops"]
    mid_stop = stops[2]
    mid_time = mid_stop["scheduled_arrival"]

    # Active at mid_stop + 5 minutes with zero delay -> anchors at mid_stop
    anchored = resolve_live_schedule_anchor(
        stops,
        delay_minutes=0,
        now_utc=mid_time + timedelta(minutes=5),
    )
    assert anchored == mid_stop["station_code"]

    # Future run (before origin departure) -> returns None
    future = resolve_live_schedule_anchor(
        stops,
        delay_minutes=0,
        now_utc=stops[0]["scheduled_arrival"] - timedelta(hours=2),
    )
    assert future is None


def test_national_schedule_ml_consistency_audit() -> None:
    from app.ml.train import audit_national_schedule_fixtures

    audit = audit_national_schedule_fixtures()
    assert audit["train_count"] >= 5000
    assert audit["station_count"] >= 7000
    assert audit["total_sections"] >= 90000
    assert audit["zero_or_negative_sections"] == 0
    assert audit["non_ascending_stop_times"] == 0
    assert audit["invalid_days_mask_trains"] == 0
    assert audit["fog_corridor_stops"] > 0


def test_checkin_single_report_cap_corroborated_median_and_rate_limit() -> None:
    from datetime import timedelta
    from app.api.routes import _resolve_crowdsourced_checkin, get_journey_repository
    from app.main import app
    from tests.test_b6_dynamodb_repo import FakeDynamoTable

    repo = JourneyRepository(table=FakeDynamoTable("raileta-checkin-corroboration"))
    now_utc = datetime.now(timezone.utc)

    # 1. Single uncorroborated report of +600m is capped at +120m with warning
    repo.save_train_checkin(
        "12728",
        now_utc - timedelta(minutes=2),
        {"train_id": "12728", "station_code": "BZA", "delay_minutes": 600, "observed_at": (now_utc - timedelta(minutes=2)).isoformat(), "reporter_id": "reporter-a"},
    )
    single_upd, single_warns = _resolve_crowdsourced_checkin(repo, "12728", retrieved_at=now_utc)
    assert single_upd is not None
    assert single_upd.delay_minutes == 120
    assert "PASSENGER_REPORTED_ANCHOR" in single_warns
    assert "SINGLE_PASSENGER_UNCORROBORATED" in single_warns

    # 2. Adding corroborating reports uses median so one outlier cannot spike delay
    repo.save_train_checkin(
        "12728",
        now_utc - timedelta(minutes=1),
        {"train_id": "12728", "station_code": "BZA", "delay_minutes": 24, "observed_at": (now_utc - timedelta(minutes=1)).isoformat(), "reporter_id": "reporter-b"},
    )
    repo.save_train_checkin(
        "12728",
        now_utc,
        {"train_id": "12728", "station_code": "BZA", "delay_minutes": 28, "observed_at": now_utc.isoformat(), "reporter_id": "reporter-c"},
    )
    multi_upd, multi_warns = _resolve_crowdsourced_checkin(repo, "12728", retrieved_at=now_utc)
    assert multi_upd is not None
    assert multi_upd.delay_minutes == 28
    assert "SINGLE_PASSENGER_UNCORROBORATED" not in multi_warns

    # 3. Rate limit blocks >10 check-ins per IP within 10 minutes even with spoofed X-Forwarded-For
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        client = TestClient(app)
        for i in range(10):
            r = client.post(
                "/v1/trains/12728/checkins",
                json={"station_code": "HYB", "reported_delay_minutes": 15},
                headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            )
            assert r.status_code == 200
        blocked = client.post(
            "/v1/trains/12728/checkins",
            json={"station_code": "HYB", "reported_delay_minutes": 15},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "CHECKIN_RATE_LIMITED"
    finally:
        app.dependency_overrides.clear()


def test_checkin_repeat_reports_from_one_reporter_do_not_corroborate() -> None:
    from datetime import timedelta
    from app.api.routes import _resolve_crowdsourced_checkin
    from tests.test_b6_dynamodb_repo import FakeDynamoTable

    repo = JourneyRepository(table=FakeDynamoTable("raileta-checkin-same-reporter"))
    now_utc = datetime.now(timezone.utc)
    for minutes_ago in (3, 2, 1):
        ts = now_utc - timedelta(minutes=minutes_ago)
        repo.save_train_checkin(
            "12728",
            ts,
            {"train_id": "12728", "station_code": "BZA", "delay_minutes": 600, "observed_at": ts.isoformat(), "reporter_id": "same-caller"},
        )

    upd, warns = _resolve_crowdsourced_checkin(repo, "12728", retrieved_at=now_utc)
    assert upd is not None
    assert upd.delay_minutes == 120
    assert "SINGLE_PASSENGER_UNCORROBORATED" in warns

    # Legacy check-ins without reporter_id are also treated as a single unknown reporter.
    legacy_repo = JourneyRepository(table=FakeDynamoTable("raileta-checkin-legacy"))
    for minutes_ago in (2, 1):
        ts = now_utc - timedelta(minutes=minutes_ago)
        legacy_repo.save_train_checkin(
            "12728",
            ts,
            {"train_id": "12728", "station_code": "BZA", "delay_minutes": 500, "observed_at": ts.isoformat()},
        )
    legacy_upd, legacy_warns = _resolve_crowdsourced_checkin(legacy_repo, "12728", retrieved_at=now_utc)
    assert legacy_upd is not None
    assert legacy_upd.delay_minutes == 120
    assert "SINGLE_PASSENGER_UNCORROBORATED" in legacy_warns


def test_checkin_http_same_ip_is_one_reporter_and_raw_ip_not_stored() -> None:
    from app.api.routes import (
        _resolve_crowdsourced_checkin,
        get_journey_repository,
        reporter_fingerprint,
    )
    from tests.test_b6_dynamodb_repo import FakeDynamoTable

    repo = JourneyRepository(table=FakeDynamoTable("raileta-checkin-http-reporter"))
    app.dependency_overrides[get_journey_repository] = lambda: repo
    try:
        client = TestClient(app)
        for _ in range(3):
            r = client.post(
                "/v1/trains/12728/checkins",
                json={"station_code": "BZA", "reported_delay_minutes": 600},
                headers={"X-Forwarded-For": "198.51.100.7"},
            )
            assert r.status_code == 200
    finally:
        app.dependency_overrides.clear()

    stored = repo.list_recent_train_checkins("12728", limit=10)
    assert stored, "check-ins should be persisted"
    fingerprints = {item.get("reporter_id") for item in stored}
    assert len(fingerprints) == 1
    fingerprint = fingerprints.pop()
    assert fingerprint and len(fingerprint) == 16
    assert "testclient" not in str(stored) and "198.51.100.7" not in str(stored)
    assert fingerprint == reporter_fingerprint("testclient")

    upd, warns = _resolve_crowdsourced_checkin(repo, "12728", retrieved_at=datetime.now(timezone.utc))
    assert upd is not None
    assert upd.delay_minutes == 120
    assert "SINGLE_PASSENGER_UNCORROBORATED" in warns
