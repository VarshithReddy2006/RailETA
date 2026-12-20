"""Routes for 24h National Schedule, 25-Zone Open-Meteo Grid, Congestion, and Check-ins."""

from __future__ import annotations

from datetime import datetime, timezone
import threading
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request

from app.api.admin_routes import require_admin_key
from app.api.routes import (
    _client_ip,
    _http_error,
    _resolve_crowdsourced_checkin,
    get_journey_repository,
    reporter_fingerprint,
)
from app.db import JourneyRepository
from app.schemas import (
    CongestionHotspotItem,
    ExplanationDriver,
    FleetTrainStatus,
    HourlyScheduleBucket,
    HourlyScheduleResponse,
    JourneyCompareRequest,
    JourneyCompareResponse,
    LifecycleEventItem,
    NationalFleetResponse,
    NationalFleetSummary,
    NationalFleetTrainItem,
    PaceStatus,
    RiskBand,
    ScenarioPresetId,
    TrainCheckinRequest,
    TrainCheckinResponse,
    TrainFogOption,
    WeatherGridResponse,
    WeatherZoneItem,
)
from app.services.congestion_service import analyze_fleet_congestion
from app.services.fleet_service import (
    _custom_route_dict,
    _evaluate_fleet_train,
    default_weather_config,
    get_active_weather_with_source,
)
from app.services.geo_weather_service import (
    get_weather_grid,
    resolve_effective_train_weather,
    resolve_route_geo_weather,
    resolve_zone_for_coords,
    sync_weather_grid_live,
)
from app.services.space_time_weather import compare_corridor_trains
from app.services.schedule_engine import (
    compute_hourly_schedule,
    evaluate_active_national_trains,
    find_nearest_station_on_route,
    format_days_label,
    get_schedule_index,
    parse_reference_ist,
    resolve_national_train_route,
)

schedule_admin_router = APIRouter(
    prefix="/v1/admin",
    tags=["admin-schedule"],
    dependencies=[Depends(require_admin_key)],
)

checkin_public_router = APIRouter(tags=["checkins"])

_CHECKIN_RATE_WINDOW_SECONDS = 600.0
_MAX_CHECKINS_PER_IP = 10
_CHECKIN_RATE_LOCK = threading.Lock()
_CHECKIN_TIMESTAMPS: dict[str, list[float]] = {}


def reset_checkin_rate_limit() -> None:
    """Clear per-IP check-in rate-limit state (used in test isolation)."""
    with _CHECKIN_RATE_LOCK:
        _CHECKIN_TIMESTAMPS.clear()


def _compute_national_train_metrics(
    sched_spd: int,
    ev: Any,
    checkin: dict[str, Any] | None = None,
) -> tuple[int, PaceStatus, int, RiskBand]:
    """Compute unified speed, pace, delay, and risk for national fleet list & detail."""
    if ev.weather_preset == ScenarioPresetId.SEVERE_FOG:
        speed_kmh = max(22, round(sched_spd * 0.39))
        pace = PaceStatus.FOG_CRAWL
    elif (
        ev.weather_preset == ScenarioPresetId.WINTER_FOG
        or ev.congestion_severity != "NONE"
        or ev.zone_delay_minutes >= 15
    ):
        speed_kmh = max(32, round(sched_spd * 0.66))
        pace = PaceStatus.SLOW
    elif ev.weather_preset == ScenarioPresetId.CLEAR and ev.zone_delay_minutes <= 3:
        speed_kmh = min(125, sched_spd + 3)
        pace = PaceStatus.FAST
    else:
        speed_kmh = sched_spd
        pace = PaceStatus.NORMAL

    total_delay = ev.zone_delay_minutes + ev.cascade_delay_minutes
    if checkin is not None:
        total_delay = max(total_delay, int(checkin.get("delay_minutes", total_delay)))

    if ev.congestion_severity == "SEVERE" or total_delay >= 35:
        risk = RiskBand.HIGH_RISK
    elif ev.congestion_severity == "MODERATE" or total_delay >= 15:
        risk = RiskBand.AT_RISK
    else:
        risk = RiskBand.SAFE

    return speed_kmh, pace, total_delay, risk


def _build_weather_grid_response(snap) -> WeatherGridResponse:
    return WeatherGridResponse(
        source=snap.source,
        synced_at=snap.synced_at,
        zones=[WeatherZoneItem(**z.to_dict()) for z in snap.zones],
    )


@schedule_admin_router.get("/schedule/hourly", response_model=HourlyScheduleResponse)
def get_hourly_schedule(
    sim_time_iso: str | None = Query(default=None),
) -> HourlyScheduleResponse:
    """Return 24-hour departure waves and active train counts for the reference IST date/time."""
    try:
        ref_ist = parse_reference_ist(sim_time_iso)
    except ValueError as exc:
        raise _http_error(422, "INVALID_SIM_TIME", f"Invalid sim_time_iso: {exc}") from exc

    data = compute_hourly_schedule(ref_ist)
    return HourlyScheduleResponse(
        reference_time_ist=data["reference_time_ist"],
        weekday=data["weekday"],
        weekday_index=data["weekday_index"],
        total_timetable_trains=data["total_timetable_trains"],
        scheduled_today_count=data["scheduled_today_count"],
        active_now_count=data["active_now_count"],
        departing_this_hour=data["departing_this_hour"],
        buckets=[
            HourlyScheduleBucket(
                hour=b.hour,
                label=b.label,
                departing_count=b.departing_count,
                active_en_route_count=b.active_en_route_count,
            )
            for b in data["buckets"]
        ],
    )


@schedule_admin_router.get("/weather/grid", response_model=WeatherGridResponse)
def read_weather_grid(
    repo: JourneyRepository = Depends(get_journey_repository),
) -> WeatherGridResponse:
    """Return the cached 25-zone Open-Meteo geo-weather grid (0 API keys)."""
    return _build_weather_grid_response(get_weather_grid(repo))


@schedule_admin_router.post("/weather/sync-grid", response_model=WeatherGridResponse)
def refresh_weather_grid(
    repo: JourneyRepository = Depends(get_journey_repository),
) -> WeatherGridResponse:
    """Force-refresh all 25 India railway zones from Open-Meteo."""
    return _build_weather_grid_response(sync_weather_grid_live(repo))


@schedule_admin_router.get("/fleet/national", response_model=NationalFleetResponse)
def get_national_fleet(
    sim_time_iso: str | None = Query(default=None),
    weather_mode: Literal["LIVE_GRID", "ADMIN_OVERRIDE"] = Query(default="LIVE_GRID"),
    train_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    min_lat: float | None = Query(default=None),
    max_lat: float | None = Query(default=None),
    min_lng: float | None = Query(default=None),
    max_lng: float | None = Query(default=None),
    limit: int = Query(default=120, ge=10, le=300),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> NationalFleetResponse:
    """Return full 24h metrics, congestion hotspots, 25-zone weather, and bounded active trains."""
    try:
        ref_ist = parse_reference_ist(sim_time_iso)
    except ValueError as exc:
        raise _http_error(422, "INVALID_SIM_TIME", f"Invalid sim_time_iso: {exc}") from exc

    sched = compute_hourly_schedule(ref_ist)
    active_snaps = sched["active_snapshots"]
    grid = get_weather_grid(repo)
    admin_wx, has_override = get_active_weather_with_source(repo)
    use_override = weather_mode == "ADMIN_OVERRIDE" and has_override

    eval_map, hotspots = analyze_fleet_congestion(
        active_snaps,
        ref_ist=ref_ist,
        grid=grid,
        admin_override=admin_wx if has_override else None,
        use_admin_override=use_override,
    )

    clean_type = (train_type or "").strip().lower()
    clean_search = (search or "").strip().lower()

    moving_slow = 0
    threatened = 0
    candidates: list[tuple[int, NationalFleetTrainItem]] = []

    for snap in active_snaps:
        tid = snap.train.train_id
        ev = eval_map[tid]
        sched_spd = snap.train.scheduled_speed_kmh
        speed_kmh, pace, total_delay, risk = _compute_national_train_metrics(sched_spd, ev)

        if pace in (PaceStatus.SLOW, PaceStatus.FOG_CRAWL):
            moving_slow += 1
        if risk in (RiskBand.AT_RISK, RiskBand.HIGH_RISK):
            threatened += 1

        # Apply optional viewport/type/search filter for bounded map/table payload
        if clean_type and clean_type != "all" and snap.train.train_type.lower() != clean_type:
            continue
        if (
            min_lat is not None
            and max_lat is not None
            and not (min_lat <= snap.current_lat <= max_lat)
        ):
            continue
        if (
            min_lng is not None
            and max_lng is not None
            and not (min_lng <= snap.current_lng <= max_lng)
        ):
            continue
        if clean_search and not (
            clean_search in tid.lower()
            or clean_search in snap.train.train_name.lower()
            or clean_search in snap.current_station_code.lower()
            or clean_search in snap.next_station_code.lower()
            or clean_search in snap.train.origin_station.lower()
            or clean_search in snap.train.destination_station.lower()
        ):
            continue

        # Rank priority: newly departed + high risk + Raj/Shatabdi/Duronto/SF + congested first
        prio = 0
        if snap.is_newly_departed:
            prio -= 60
        if risk == RiskBand.HIGH_RISK:
            prio -= 40
        elif risk == RiskBand.AT_RISK:
            prio -= 20
        if ev.congestion_severity == "SEVERE":
            prio -= 30
        if snap.train.train_type in ("Raj", "Drnt", "Shtb", "SF", "GR", "SKr"):
            prio -= 10
        if tid in ("12302", "12728", "12734", "12759", "17603"):
            prio -= 50

        candidates.append(
            (
                prio,
                NationalFleetTrainItem(
                    train_id=tid,
                    train_name=snap.train.train_name,
                    train_type=snap.train.train_type,
                    days_mask=snap.train.days_mask,
                    days_label=format_days_label(snap.train.days_mask),
                    origin_station=snap.train.origin_station,
                    destination_station=snap.train.destination_station,
                    route_label=f"{snap.train.origin_station} → {snap.train.destination_station}",
                    current_lat=snap.current_lat,
                    current_lng=snap.current_lng,
                    current_station_code=snap.current_station_code,
                    current_station_name=snap.current_station_name,
                    next_station_code=snap.next_station_code,
                    next_station_name=snap.next_station_name,
                    current_segment=snap.current_segment,
                    progress_pct=snap.progress_pct,
                    speed_kmh=speed_kmh,
                    scheduled_speed_kmh=sched_spd,
                    pace_status=pace,
                    delay_minutes_p50=total_delay,
                    eta_next_stop_min=snap.eta_next_stop_min,
                    geo_weather_summary=ev.weather_summary,
                    geo_weather_preset=ev.weather_preset,
                    headway_gap_minutes=ev.headway_gap_minutes,
                    congestion_severity=ev.congestion_severity,  # type: ignore[arg-type]
                    risk_band=risk,
                    is_newly_departed=snap.is_newly_departed,
                    is_custom=False,
                    scheduled_departure_hhmm=snap.scheduled_departure_hhmm,
                    scheduled_arrival_hhmm=snap.scheduled_arrival_hhmm,
                ),
            )
        )

    # Also include Admin-added custom trains cleanly inside the unified National Fleet
    seen_custom_ids = {item.train_id for _, item in candidates}
    today_date = ref_ist.date()
    for custom in repo.list_custom_fleet_trains():
        cid = str(custom.get("train_id", "")).upper()
        if not cid or cid in seen_custom_ids:
            continue
        c_route = _custom_route_dict(custom, today_date)
        c_wx = admin_wx if use_override else default_weather_config()
        c_status = _evaluate_fleet_train(c_route, c_wx, today_date, is_custom=True)
        z_state, z_preset, _, z_delay = resolve_effective_train_weather(
            grid=grid,
            lat=c_status.current_lat,
            lng=c_status.current_lng,
            admin_override=admin_wx,
            use_admin_override=use_override,
        )
        candidates.append(
            (
                -100,
                NationalFleetTrainItem(
                    train_id=c_status.train_id,
                    train_name=c_status.train_name,
                    train_type=c_status.train_type,
                    days_mask="1111111",
                    days_label="Custom",
                    origin_station=c_status.origin_station,
                    destination_station=c_status.destination_station,
                    route_label=c_status.route_label,
                    current_lat=c_status.current_lat,
                    current_lng=c_status.current_lng,
                    current_station_code=c_status.current_station_code,
                    current_station_name=c_status.current_station_name,
                    next_station_code=c_status.next_station_code,
                    next_station_name=c_status.next_station_name,
                    current_segment=c_status.current_segment,
                    progress_pct=c_status.progress_pct,
                    speed_kmh=c_status.speed_kmh,
                    scheduled_speed_kmh=c_status.scheduled_speed_kmh,
                    pace_status=c_status.pace_status,
                    delay_minutes_p50=max(c_status.delay_minutes_p50, z_delay if not use_override else c_status.delay_minutes_p50),
                    eta_next_stop_min=18,
                    geo_weather_summary=admin_wx.weather_summary if use_override else z_state.summary,
                    geo_weather_preset=admin_wx.preset_id if use_override else z_preset,
                    headway_gap_minutes=None,
                    congestion_severity="NONE",
                    risk_band=c_status.risk_band,
                    is_newly_departed=False,
                    is_custom=True,
                ),
            )
        )

    candidates.sort(key=lambda item: (item[0], item[1].train_id))
    selected_items: list[NationalFleetTrainItem] = []
    checkin_count = 0

    for _, item in candidates[:limit]:
        checkin = repo.get_latest_train_checkin(item.train_id)
        if checkin is not None:
            checkin_count += 1
            c_delay = int(checkin.get("delay_minutes", item.delay_minutes_p50))
            updated_delay = max(item.delay_minutes_p50, c_delay)
            updated_risk = (
                RiskBand.HIGH_RISK
                if updated_delay >= 35
                else (RiskBand.AT_RISK if updated_delay >= 15 else item.risk_band)
            )
            item = item.model_copy(
                update={
                    "has_live_checkin": True,
                    "checkin_station_code": str(checkin.get("station_code") or ""),
                    "delay_minutes_p50": updated_delay,
                    "risk_band": updated_risk,
                }
            )
        selected_items.append(item)

    lifecycle_raw = sched.get("lifecycle_events") or []
    spawned_events = [e for e in lifecycle_raw if e.event == "SPAWNED"]
    completed_events = [e for e in lifecycle_raw if e.event == "COMPLETED"]
    ordered_events = (spawned_events[:6] + completed_events[:6])

    return NationalFleetResponse(
        weather_mode="ADMIN_OVERRIDE" if use_override else "LIVE_GRID",
        reference_time_ist=sched["reference_time_ist"],
        weekday=sched["weekday"],
        summary=NationalFleetSummary(
            total_timetable_trains=sched["total_timetable_trains"],
            scheduled_today_count=sched["scheduled_today_count"],
            active_now_count=sched["active_now_count"],
            departing_this_hour=sched["departing_this_hour"],
            shown_trains_count=len(selected_items),
            moving_slow_count=moving_slow,
            congestion_hotspots_count=len(hotspots),
            threatened_connections_count=threatened,
            active_checkin_count=checkin_count,
            newly_departed_count=len(spawned_events),
            recently_completed_count=len(completed_events),
        ),
        hourly_buckets=[
            HourlyScheduleBucket(
                hour=b.hour,
                label=b.label,
                departing_count=b.departing_count,
                active_en_route_count=b.active_en_route_count,
            )
            for b in sched["buckets"]
        ],
        weather_grid=_build_weather_grid_response(grid),
        congestion_hotspots=[CongestionHotspotItem(**h.to_dict()) for h in hotspots[:12]],
        lifecycle_events=[
            LifecycleEventItem(
                train_id=e.train_id,
                train_name=e.train_name,
                station_code=e.station_code,
                time_hhmm=e.time_hhmm,
                event=e.event,  # type: ignore[arg-type]
            )
            for e in ordered_events
        ],
        trains=selected_items,
    )


@schedule_admin_router.get("/fleet/national/{train_id}", response_model=FleetTrainStatus)
def get_national_train_detail(
    train_id: str,
    sim_time_iso: str | None = Query(default=None),
    weather_mode: Literal["LIVE_GRID", "ADMIN_OVERRIDE"] = Query(default="LIVE_GRID"),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> FleetTrainStatus:
    """Return full stop-by-stop FleetTrainStatus for ANY of the 5,197 trains or custom trains."""
    clean_train = train_id.strip().upper()
    try:
        ref_ist = parse_reference_ist(sim_time_iso)
    except ValueError as exc:
        raise _http_error(422, "INVALID_SIM_TIME", f"Invalid sim_time_iso: {exc}") from exc

    today_date = ref_ist.date()
    admin_wx, has_override = get_active_weather_with_source(repo)
    use_override = weather_mode == "ADMIN_OVERRIDE" and has_override

    custom = repo.get_custom_fleet_train(clean_train)
    if custom is not None:
        c_route = _custom_route_dict(custom, today_date)
        wx = admin_wx if use_override else default_weather_config()
        return _evaluate_fleet_train(c_route, wx, today_date, is_custom=True)

    idx = get_schedule_index()
    train = idx.by_id.get(clean_train)
    if train is None:
        raise _http_error(404, "TRAIN_NOT_FOUND", f"Train '{clean_train}' was not found.")

    route = resolve_national_train_route(
        clean_train,
        train.origin_station,
        train.destination_station,
        today_date,
    )
    if route is None:
        raise _http_error(404, "TRAIN_NOT_FOUND", f"Route for '{clean_train}' could not be resolved.")

    if use_override:
        wx = admin_wx
    else:
        zone, z_preset, z_factor, z_delay = resolve_route_geo_weather(repo, route["stops"])
        wx = default_weather_config().model_copy(
            update={
                "preset_id": z_preset,
                "initial_delay_minutes": z_delay,
                "disruption_factor": z_factor,
                "visibility_km": zone.visibility_km if zone else 10.0,
                "temperature_c": zone.temperature_c if zone else 26.0,
                "weather_summary": zone.summary if zone else "Clear Sky · 26°C · 10.0 km vis",
            }
        )

    # Set current progress and unified speed/delay/congestion metrics based on ref_ist if active
    snaps, _ = evaluate_active_national_trains(ref_ist)
    active_snap = next((s for s in snaps if s.train.train_id == clean_train), None)
    status = _evaluate_fleet_train(route, wx, today_date, is_custom=False)
    if active_snap is not None:
        grid = get_weather_grid(repo)
        eval_map, _ = analyze_fleet_congestion(
            snaps,
            ref_ist=ref_ist,
            grid=grid,
            admin_override=admin_wx if has_override else None,
            use_admin_override=use_override,
        )
        ev = eval_map.get(clean_train)
        checkin_update, _ = _resolve_crowdsourced_checkin(
            repo, clean_train, retrieved_at=datetime.now(timezone.utc)
        )
        checkin = (
            {"station_code": checkin_update.station_code, "delay_minutes": checkin_update.delay_minutes}
            if checkin_update is not None
            else None
        )
        updates: dict[str, Any] = {
            "progress_pct": active_snap.progress_pct,
            "current_lat": active_snap.current_lat,
            "current_lng": active_snap.current_lng,
            "current_station_code": active_snap.current_station_code,
            "current_station_name": active_snap.current_station_name,
            "next_station_code": active_snap.next_station_code,
            "next_station_name": active_snap.next_station_name,
            "current_segment": active_snap.current_segment,
        }
        if ev is not None:
            sched_spd = active_snap.train.scheduled_speed_kmh
            speed_kmh, pace, total_delay, risk = _compute_national_train_metrics(
                sched_spd, ev, checkin=checkin
            )
            speed_delta_pct = round(((speed_kmh - sched_spd) / max(1, sched_spd)) * 100)
            updates.update(
                {
                    "speed_kmh": speed_kmh,
                    "scheduled_speed_kmh": sched_spd,
                    "speed_delta_pct": speed_delta_pct,
                    "pace_status": pace,
                    "delay_minutes_p50": total_delay,
                    "risk_band": risk,
                    "is_in_fog_zone": ev.weather_preset
                    in (ScenarioPresetId.WINTER_FOG, ScenarioPresetId.SEVERE_FOG),
                    "drivers": [
                        ExplanationDriver(
                            factor="Location Geo-Weather",
                            impact_label=ev.weather_summary,
                            description=f"Open-Meteo spatial cell at {active_snap.current_segment}.",
                        ),
                        ExplanationDriver(
                            factor="Headway / Congestion State",
                            impact_label=(
                                f"{ev.congestion_severity} ({ev.headway_gap_minutes}m gap)"
                                if ev.congestion_severity != "NONE"
                                else "CLEAR"
                            ),
                            description="Calculated from overlapping active schedule windows.",
                        ),
                        ExplanationDriver(
                            factor="Total Delay & Check-in Offset",
                            impact_label=f"+{total_delay} min",
                            description=(
                                f"Includes live check-in at {checkin.get('station_code')}."
                                if checkin is not None
                                else f"Next stop {active_snap.next_station_code} in {active_snap.eta_next_stop_min} min."
                            ),
                        ),
                    ],
                }
            )
        status = status.model_copy(update=updates)
    return status


@checkin_public_router.post("/v1/trains/{train_id}/checkins", response_model=TrainCheckinResponse)
def submit_train_checkin(
    train_id: str,
    body: TrainCheckinRequest,
    request: Request,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> TrainCheckinResponse:
    """Record a privacy-safe station-snapped passenger check-in (never stores raw GPS coords)."""
    client_ip = _client_ip(request)
    now_mono = time.monotonic()
    with _CHECKIN_RATE_LOCK:
        recent = [
            ts for ts in _CHECKIN_TIMESTAMPS.get(client_ip, [])
            if (now_mono - ts) < _CHECKIN_RATE_WINDOW_SECONDS
        ]
        if len(recent) >= _MAX_CHECKINS_PER_IP:
            raise _http_error(
                429,
                "CHECKIN_RATE_LIMITED",
                "Too many passenger delay check-ins from this IP. Please retry in a few minutes.",
            )
        recent.append(now_mono)
        _CHECKIN_TIMESTAMPS[client_ip] = recent
    clean_train = train_id.strip().upper()
    if not clean_train or "#" in clean_train:
        raise _http_error(422, "INVALID_TRAIN_ID", "train_id must be non-empty and free of '#'.")

    idx = get_schedule_index()
    snapped_code: str
    snapped_name: str
    dist_km = 0.0
    st_lat: float
    st_lng: float

    if body.station_code and body.station_code.strip():
        req_code = body.station_code.strip().upper()
        st_obj = idx.station_by_code.get(req_code)
        if st_obj is None:
            raise _http_error(
                422,
                "UNKNOWN_STATION_CODE",
                f"Station code '{req_code}' was not found in the railway index.",
            )
        snapped_code = req_code
        snapped_name = str(st_obj["n"])
        st_lat = float(st_obj["la"])
        st_lng = float(st_obj["ln"])
    else:
        assert body.lat is not None and body.lng is not None
        matched = find_nearest_station_on_route(clean_train, body.lat, body.lng, max_distance_km=45.0)
        if matched is None:
            raise _http_error(
                422,
                "NO_NEARBY_STATION",
                "Could not match your location within 45 km of any scheduled station.",
            )
        snapped_code, snapped_name, dist_km = matched
        st_obj = idx.station_by_code.get(snapped_code, {})
        st_lat = float(st_obj.get("la", 21.15))
        st_lng = float(st_obj.get("ln", 79.08))

    observed_dt = (body.observed_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # Persist station code + reported delay only (raw lat/lng deliberately excluded)
    repo.save_train_checkin(
        clean_train,
        observed_dt,
        {
            "train_id": clean_train,
            "station_code": snapped_code,
            "station_name": snapped_name,
            "delay_minutes": max(0, min(720, body.reported_delay_minutes)),
            "observed_at": observed_dt.isoformat(),
            "source_type": "CROWDSOURCED",
            "source_name": "Passenger Station Check-in (Crowdsourced / Unverified)",
            # Keyed hash of the caller IP (raw IP never stored) so repeat reports from
            # one caller collapse to a single reporter during corroboration.
            "reporter_id": reporter_fingerprint(client_ip),
        },
    )

    grid = get_weather_grid(repo)
    zone = resolve_zone_for_coords(grid, st_lat, st_lng)

    return TrainCheckinResponse(
        train_id=clean_train,
        snapped_station_code=snapped_code,
        snapped_station_name=snapped_name,
        snap_distance_km=dist_km,
        reported_delay_minutes=body.reported_delay_minutes,
        observed_at=observed_dt,
        zone_weather_summary=zone.summary,
    )


@checkin_public_router.post("/v1/journeys/compare", response_model=JourneyCompareResponse)
def compare_corridor_fog(body: JourneyCompareRequest) -> JourneyCompareResponse:
    """Rank matching India corridor trains by hourly Open-Meteo crossing-time fog exposure."""
    orig = body.origin_station.strip().upper()
    dest = body.destination_station.strip().upper()
    ranked = compare_corridor_trains(
        orig,
        dest,
        body.journey_date,
        limit=body.limit,
        selected_train_id=body.selected_train_id,
    )
    return JourneyCompareResponse(
        origin_station=orig,
        destination_station=dest,
        journey_date=body.journey_date,
        trains=[TrainFogOption.model_validate(item) for item in ranked],
    )
