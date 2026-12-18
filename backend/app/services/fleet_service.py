"""Admin multi-train fleet telemetry, speed/pace modeling, and weather broadcast service."""

from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
import threading
import time
from typing import Any

from pydantic import ValidationError

from app.db import JourneyRepository
from app.schemas import (
    AdminFleetResponse,
    AdminFleetSummary,
    AdminWeatherConfig,
    AdminWeatherUpdateRequest,
    ExplanationDriver,
    FleetTrainCreateRequest,
    FleetTrainStatus,
    PaceStatus,
    RiskBand,
    ScenarioPresetId,
    TransferSource,
)
from app.services.connection_risk import evaluate_connection_risk
from app.services.data_provider import (
    IST_OFFSET,
    get_route_for_journey,
    load_routes_fixture,
    load_scenarios_fixture,
)
from app.services.propagation import propagate_route
from app.services.scenario_adapter import apply_scenario

logger = logging.getLogger("raileta")

_FLEET_CACHE_TTL_SECONDS = 20.0
_MAX_FLEET_CACHE_ENTRIES = 8
_FLEET_CACHE_LOCK = threading.Lock()
_FLEET_CACHE: OrderedDict[tuple[Any, ...], tuple[float, AdminFleetResponse]] = OrderedDict()


class FleetConflictError(ValueError):
    """Raised when adding or deleting a train conflicts with an existing fixture or custom train."""


class FleetNotFoundError(ValueError):
    """Raised when a requested custom train does not exist."""


def invalidate_fleet_cache() -> None:
    """Clear the cached Admin fleet responses (used on mutations and in test isolation)."""
    with _FLEET_CACHE_LOCK:
        _FLEET_CACHE.clear()


_PRESET_DEFAULTS: dict[ScenarioPresetId, dict[str, Any]] = {
    ScenarioPresetId.CLEAR: {
        "delay": 0,
        "factor": 1.0,
        "summary": "Clear Sky · 26°C · 10.0 km vis",
        "visibility_km": 10.0,
        "temperature_c": 26.0,
    },
    ScenarioPresetId.MODERATE_DELAY: {
        "delay": 20,
        "factor": 1.1,
        "summary": "Light Rain · 21°C · 4.2 km vis",
        "visibility_km": 4.2,
        "temperature_c": 21.0,
    },
    ScenarioPresetId.WINTER_FOG: {
        "delay": 35,
        "factor": 1.25,
        "summary": "Winter Fog · 16°C · 1.4 km vis",
        "visibility_km": 1.4,
        "temperature_c": 16.0,
    },
    ScenarioPresetId.SEVERE_FOG: {
        "delay": 35,
        "factor": 1.5,
        "summary": "Dense Fog · 14°C · 0.6 km vis",
        "visibility_km": 0.6,
        "temperature_c": 14.0,
    },
}

_TRAIN_BASE_SPECS: dict[str, dict[str, Any]] = {
    "12728": {"speed": 76, "progress": 64.0, "delay_bias": -33, "cutoff_offset_min": 55},
    "12302": {"speed": 82, "progress": 34.0, "delay_bias": 0, "cutoff_offset_min": 20},
    "12734": {"speed": 64, "progress": 52.0, "delay_bias": -21, "cutoff_offset_min": 35},
    "12759": {"speed": 74, "progress": 71.0, "delay_bias": -31, "cutoff_offset_min": 75},
    "12740": {"speed": 78, "progress": 45.0, "delay_bias": -15, "cutoff_offset_min": 40},
    "DEMO-101": {"speed": 72, "progress": 28.0, "delay_bias": 0, "cutoff_offset_min": 35},
}

_MAJOR_INDIA_STATIONS: dict[str, tuple[str, float, float]] = {
    "HYB": ("HYDERABAD DECCAN", 17.3924, 78.4673),
    "SC": ("SECUNDERABAD JN", 17.4344, 78.5013),
    "KCG": ("KACHEGUDA", 17.376, 78.497),
    "VSKP": ("VISAKHAPATNAM", 17.7219, 83.2896),
    "TPTY": ("TIRUPATI MAIN", 13.6276, 79.419),
    "VSG": ("VASCO DA GAMA", 15.3991, 73.812),
    "MAO": ("MADGAON", 15.2683, 73.969),
    "MAS": ("CHENNAI CENTRAL", 13.0848, 80.2749),
    "MS": ("CHENNAI EGMORE", 13.0777, 80.2602),
    "NDLS": ("NEW DELHI", 28.6429, 77.2191),
    "HWH": ("HOWRAH JN", 22.5839, 88.3426),
    "CSMT": ("MUMBAI CSMT", 18.9398, 72.8355),
    "LTT": ("LOKMANYA TILAK TERM", 19.069, 72.8918),
    "PUNE": ("PUNE JN", 18.5289, 73.8744),
    "SBC": ("KSR BENGALURU", 12.9781, 77.5697),
    "YPR": ("YESVANTPUR JN", 13.0238, 77.5504),
    "BZA": ("VIJAYAWADA JN", 16.5186, 80.6199),
    "KZJ": ("KAZIPET JN", 17.9784, 79.5122),
    "WL": ("WARANGAL", 17.9689, 79.613),
    "CNB": ("KANPUR CENTRAL", 26.4539, 80.3512),
    "PRYJ": ("PRAYAGRAJ JN", 25.4461, 81.8256),
    "DDU": ("PT DEEN DAYAL UPADHYAYA", 25.2797, 83.1202),
    "GAYA": ("GAYA JN", 24.8035, 84.9999),
    "NGP": ("NAGPUR", 21.1519, 79.0888),
    "BPL": ("BHOPAL JN", 23.2683, 77.4134),
    "ADI": ("AHMEDABAD JN", 23.0268, 72.6009),
    "JP": ("JAIPUR", 26.9196, 75.7878),
    "LKO": ("LUCKNOW NR", 26.8318, 80.9209),
    "PNBE": ("PATNA JN", 25.6029, 85.1376),
    "BBS": ("BHUBANESWAR", 20.2669, 85.8436),
    "GHY": ("GUWAHATI", 26.1825, 91.7495),
}


_DEFAULT_WEATHER_UPDATED_AT = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)


def default_weather_config() -> AdminWeatherConfig:
    """Return neutral baseline weather when DynamoDB has no saved override."""
    return AdminWeatherConfig(
        preset_id=ScenarioPresetId.CLEAR,
        initial_delay_minutes=0,
        disruption_factor=1.0,
        simulate_stale=False,
        weather_summary="Clear Sky · 26°C · 10.0 km vis",
        visibility_km=10.0,
        temperature_c=26.0,
        updated_at=_DEFAULT_WEATHER_UPDATED_AT,
    )


def build_weather_config(req: AdminWeatherUpdateRequest) -> AdminWeatherConfig:
    """Resolve explicit or preset-default AdminWeatherConfig."""
    preset_meta = _PRESET_DEFAULTS[req.preset_id]
    scenarios = load_scenarios_fixture().get("presets", {})
    fixture_preset = scenarios.get(req.preset_id.value, {})
    factor = (
        req.disruption_factor
        if req.disruption_factor is not None
        else float(fixture_preset.get("disruption_factor", preset_meta["factor"]))
    )
    vis = req.visibility_km if req.visibility_km is not None else float(preset_meta["visibility_km"])
    temp = req.temperature_c if req.temperature_c is not None else float(preset_meta["temperature_c"])
    summary = (
        req.weather_summary.strip()
        if req.weather_summary and req.weather_summary.strip()
        else str(preset_meta["summary"])
    )
    return AdminWeatherConfig(
        preset_id=req.preset_id,
        initial_delay_minutes=req.initial_delay_minutes,
        disruption_factor=factor,
        simulate_stale=req.simulate_stale,
        weather_summary=summary,
        visibility_km=vis,
        temperature_c=temp,
        updated_at=datetime.now(timezone.utc),
    )


def get_active_weather_with_source(repo: JourneyRepository) -> tuple[AdminWeatherConfig, bool]:
    """Load persisted weather and report whether an Admin broadcast override is active."""
    raw = repo.get_corridor_weather()
    if not raw:
        return default_weather_config(), False
    try:
        return AdminWeatherConfig.model_validate(raw), True
    except ValidationError as exc:
        logger.warning(
            "Invalid corridor weather record in repository; using default weather: %s",
            exc,
        )
        return default_weather_config(), False


def get_active_weather(repo: JourneyRepository) -> AdminWeatherConfig:
    """Load persisted corridor weather from DynamoDB or fall back safely on invalid records."""
    config, _ = get_active_weather_with_source(repo)
    return config


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _lookup_station_info(code: str) -> tuple[str, float, float]:
    clean = code.strip().upper()
    routes_map = load_routes_fixture().get("routes", {})
    for route_data in routes_map.values():
        for st in route_data.get("stops", []):
            if str(st.get("station_code", "")).upper() == clean:
                return (
                    str(st.get("station_name") or clean),
                    float(st["lat"]),
                    float(st["lng"]),
                )
    if clean in _MAJOR_INDIA_STATIONS:
        return _MAJOR_INDIA_STATIONS[clean]
    raise ValueError(
        f"Unknown station code '{clean}'. Provide explicit stop coordinates or select a known station."
    )


def _custom_route_dict(custom: dict[str, Any], journey_date: date) -> dict[str, Any]:
    """Convert a persisted custom FleetTrainCreateRequest dict into a propagation-ready route."""
    stops_raw = custom.get("stops") or []
    if len(stops_raw) < 2:
        orig_name, orig_lat, orig_lng = _lookup_station_info(custom["origin_station"])
        dest_name, dest_lat, dest_lng = _lookup_station_info(custom["destination_station"])
        dist_km = max(30.0, _haversine_km(orig_lat, orig_lng, dest_lat, dest_lng))
        sched_speed = max(25, int(custom.get("scheduled_speed_kmh", 62)))
        total_min = max(45, round((dist_km / sched_speed) * 60))
        arr_dt = datetime(
            journey_date.year, journey_date.month, journey_date.day, 8, 0, tzinfo=IST_OFFSET
        ) + timedelta(minutes=total_min)
        day_off = max(0, (arr_dt.date() - journey_date).days)
        stops_raw = [
            {
                "station_code": custom["origin_station"],
                "station_name": orig_name,
                "lat": orig_lat,
                "lng": orig_lng,
                "scheduled_arrival_hhmm": None,
                "scheduled_departure_hhmm": "08:00",
                "day_offset": 0,
                "dwell_minutes": 0,
                "is_fog_corridor": orig_lat >= 22.0,
            },
            {
                "station_code": custom["destination_station"],
                "station_name": dest_name,
                "lat": dest_lat,
                "lng": dest_lng,
                "scheduled_arrival_hhmm": arr_dt.strftime("%H:%M"),
                "scheduled_departure_hhmm": None,
                "day_offset": day_off,
                "dwell_minutes": 0,
                "is_fog_corridor": dest_lat >= 22.0,
            },
        ]

    resolved_stops: list[dict[str, Any]] = []
    resolved_sections: list[dict[str, Any]] = []
    prev_dt = datetime(
        journey_date.year, journey_date.month, journey_date.day, 8, 0, tzinfo=IST_OFFSET
    ).astimezone(timezone.utc)
    sched_speed = max(25, int(custom.get("scheduled_speed_kmh", 62)))

    for idx, st in enumerate(stops_raw):
        hhmm = st.get("scheduled_arrival_hhmm") or st.get("scheduled_departure_hhmm")
        if hhmm and ":" in str(hhmm):
            hh, mm = (int(x) for x in str(hhmm).split(":")[:2])
            day_off = int(st.get("day_offset", 0))
            dt = (
                datetime(
                    journey_date.year, journey_date.month, journey_date.day, hh, mm, tzinfo=IST_OFFSET
                )
                + timedelta(days=day_off)
            ).astimezone(timezone.utc)
            if idx > 0 and dt <= prev_dt:
                dt = prev_dt + timedelta(minutes=35)
        else:
            dt = prev_dt if idx == 0 else prev_dt + timedelta(minutes=45)

        sec_rt = 0 if idx == 0 else max(10, int((dt - prev_dt).total_seconds() // 60))
        prev_dt = dt
        dwell = 0 if (idx == 0 or idx == len(stops_raw) - 1) else int(st.get("dwell_minutes", 2))

        resolved_stops.append(
            {
                "station_code": str(st["station_code"]).upper(),
                "station_name": str(st["station_name"]),
                "lat": float(st["lat"]),
                "lng": float(st["lng"]),
                "dwell_minutes": dwell,
                "section_runtime_minutes": sec_rt,
                "is_fog_corridor": bool(st.get("is_fog_corridor", False)),
                "is_major_stop": True,
                "scheduled_arrival": dt,
                "scheduled_departure": dt + timedelta(minutes=dwell),
            }
        )

    for idx in range(len(resolved_stops) - 1):
        a = resolved_stops[idx]
        b = resolved_stops[idx + 1]
        dist = max(5.0, _haversine_km(a["lat"], a["lng"], b["lat"], b["lng"]))
        rt = b["section_runtime_minutes"] or max(10, int((dist / sched_speed) * 60))
        b["section_runtime_minutes"] = rt
        resolved_sections.append(
            {
                "section_id": f"{a['station_code']}-{b['station_code']}",
                "from_station": a["station_code"],
                "to_station": b["station_code"],
                "scheduled_runtime_minutes": rt,
                "min_runtime_minutes": max(1.0, round(0.85 * rt, 2)),
                "max_runtime_minutes": max(float(rt), round(2.5 * rt, 2)),
                "is_disruption_prone": bool(a["is_fog_corridor"] or b["is_fog_corridor"]),
                "is_fog_corridor": bool(a["is_fog_corridor"] or b["is_fog_corridor"]),
            }
        )

    return {
        "train_id": str(custom["train_id"]).upper(),
        "train_name": str(custom["train_name"]),
        "train_type": "Custom",
        "origin_station": resolved_stops[0]["station_code"],
        "destination_station": resolved_stops[-1]["station_code"],
        "journey_date": journey_date,
        "source_name": "Admin Simulation Fleet",
        "stops": resolved_stops,
        "sections": resolved_sections,
        "custom_meta": custom,
    }


def _evaluate_fleet_train(
    route: dict[str, Any],
    weather: AdminWeatherConfig,
    journey_date: date,
    is_custom: bool,
) -> FleetTrainStatus:
    train_id = str(route["train_id"])
    spec = _TRAIN_BASE_SPECS.get(
        train_id,
        {"speed": 70, "progress": 38.0, "delay_bias": -10, "cutoff_offset_min": 40},
    )
    custom_meta = route.get("custom_meta") or {}

    scheduled_speed = int(custom_meta.get("scheduled_speed_kmh", spec["speed"]))
    progress_pct = float(custom_meta.get("starting_progress_pct", spec["progress"]))

    if is_custom:
        base_delay = int(custom_meta.get("initial_delay_minutes", 15))
        effective_delay = max(0, base_delay + round(weather.initial_delay_minutes * 0.4))
    else:
        effective_delay = max(0, weather.initial_delay_minutes + int(spec["delay_bias"]))

    has_fog_stops = any(bool(s.get("is_fog_corridor")) for s in route["stops"])
    is_northern_fog = any(float(s.get("lat") or 0.0) >= 22.0 for s in route["stops"])
    weather_is_foggy = weather.preset_id in (ScenarioPresetId.WINTER_FOG, ScenarioPresetId.SEVERE_FOG)
    effective_factor = (
        weather.disruption_factor
        if (has_fog_stops or is_northern_fog or not weather_is_foggy)
        else min(1.15, weather.disruption_factor)
    )

    applied = apply_scenario(
        train_id=train_id,
        delay_minutes=effective_delay,
        disruption_factor=effective_factor,
        preset_id=weather.preset_id,
        station_code=route["stops"][0]["station_code"],
        origin_station=route["origin_station"],
        destination_station=route["destination_station"],
        journey_date=journey_date if not is_custom else None,
        simulate_stale=weather.simulate_stale,
    )
    propagation = propagate_route(
        route,
        latest_update=applied.update,
        initial_delay_minutes=effective_delay,
        disruption_factor=effective_factor,
        is_stale=weather.simulate_stale,
        enable_ml=False,
    )

    sections = propagation.sections
    scaled = (progress_pct / 100.0) * max(1, len(sections) - 1)
    idx = min(int(math.floor(scaled)), max(0, len(sections) - 2))
    local_t = max(0.0, min(1.0, scaled - idx))

    cur_sec = sections[idx]
    nxt_sec = sections[min(idx + 1, len(sections) - 1)]
    cur_lat = float(cur_sec.lat or 17.39) + (float(nxt_sec.lat or 17.72) - float(cur_sec.lat or 17.39)) * local_t
    cur_lng = float(cur_sec.lng or 78.47) + (float(nxt_sec.lng or 83.29) - float(cur_sec.lng or 78.47)) * local_t

    is_in_fog_zone = bool(
        (cur_sec.is_disrupted or nxt_sec.is_disrupted)
        or (weather_is_foggy and (is_northern_fog or has_fog_stops))
    )

    # Derive pace status consistently from preset_id + fog zone + delay
    if is_in_fog_zone and weather.preset_id == ScenarioPresetId.SEVERE_FOG:
        speed_kmh = max(24, round(scheduled_speed * 0.39))
        pace_status = PaceStatus.FOG_CRAWL
    elif is_in_fog_zone or effective_delay >= 15:
        speed_kmh = max(34, round(scheduled_speed * 0.68))
        pace_status = PaceStatus.SLOW
    elif effective_delay <= 3 and weather.preset_id == ScenarioPresetId.CLEAR:
        speed_kmh = min(130, scheduled_speed + 4)
        pace_status = PaceStatus.FAST
    else:
        speed_kmh = scheduled_speed
        pace_status = PaceStatus.NORMAL

    speed_delta_pct = round(((speed_kmh - scheduled_speed) / max(1, scheduled_speed)) * 100)

    # Connection evaluation: honor custom train connection_cutoff_hhmm when supplied
    min_transfer = int(custom_meta.get("min_transfer_minutes", 25))
    cutoff_hhmm = custom_meta.get("connection_cutoff_hhmm")
    if is_custom and isinstance(cutoff_hhmm, str) and ":" in cutoff_hhmm:
        ch, cm = (int(x) for x in cutoff_hhmm.split(":")[:2])
        sched_arr_ist = propagation.arrival.scheduled_at.astimezone(IST_OFFSET)
        conn_ist = sched_arr_ist.replace(hour=ch, minute=cm, second=0, microsecond=0)
        if conn_ist < sched_arr_ist - timedelta(hours=6):
            conn_ist += timedelta(days=1)
        conn_dep = conn_ist.astimezone(timezone.utc)
    else:
        cutoff_minutes = int(spec.get("cutoff_offset_min", 40))
        conn_dep = propagation.arrival.scheduled_at + timedelta(minutes=cutoff_minutes + min_transfer)

    # Only shift past dates forward for demo evaluation, and flag connection_is_demo=True transparently
    connection_is_demo = False
    if conn_dep <= datetime.now(timezone.utc):
        connection_is_demo = True
        conn_dep = conn_dep + timedelta(days=365)
        arr_for_risk = propagation.arrival.model_copy(
            update={
                "scheduled_at": propagation.arrival.scheduled_at + timedelta(days=365),
                "p10": propagation.arrival.p10 + timedelta(days=365),
                "p50": propagation.arrival.p50 + timedelta(days=365),
                "p90": propagation.arrival.p90 + timedelta(days=365),
            }
        )
        conn_eval = evaluate_connection_risk(
            arrival=arr_for_risk,
            departure_at=conn_dep,
            minimum_transfer_minutes=min_transfer,
            transfer_source=TransferSource.USER_CONFIGURED,
        )
    else:
        conn_eval = evaluate_connection_risk(
            arrival=propagation.arrival,
            departure_at=conn_dep,
            minimum_transfer_minutes=min_transfer,
            transfer_source=TransferSource.USER_CONFIGURED,
        )

    drivers = [
        ExplanationDriver(
            factor=f"Weather Impact ({weather.preset_id.value.replace('_', ' ').title()})",
            impact_label=f"{effective_factor:.2f}x",
            description=(
                f"Visibility {weather.visibility_km:.1f} km restricts speed to {speed_kmh} km/h."
                if is_in_fog_zone
                else "Clear downstream visibility allows normal pace."
            ),
        ),
        ExplanationDriver(
            factor="Origin / Observed Delay",
            impact_label=f"+{effective_delay} min",
            description=f"Anchored at {route['origin_station']} with +{effective_delay} min delay.",
        ),
        ExplanationDriver(
            factor="Intermediate Station Dwell",
            impact_label=f"{propagation.total_intermediate_dwell_minutes} min total",
            description=f"Across {len(sections)} scheduled halts to {route['destination_station']}.",
        ),
    ]

    p50_delay = max(
        0, round((propagation.arrival.p50 - propagation.arrival.scheduled_at).total_seconds() / 60.0)
    )

    return FleetTrainStatus(
        train_id=train_id,
        train_name=str(route["train_name"]),
        train_type=str(route.get("train_type", "Exp")),
        origin_station=str(route["origin_station"]),
        destination_station=str(route["destination_station"]),
        route_label=f"{route['origin_station']} → {route['destination_station']}",
        current_lat=round(cur_lat, 4),
        current_lng=round(cur_lng, 4),
        current_station_code=cur_sec.station_code,
        current_station_name=cur_sec.station_name,
        next_station_code=nxt_sec.station_code,
        next_station_name=nxt_sec.station_name,
        current_segment=f"{cur_sec.station_code} - {nxt_sec.station_code}",
        progress_pct=round(progress_pct, 1),
        speed_kmh=speed_kmh,
        scheduled_speed_kmh=scheduled_speed,
        speed_delta_pct=speed_delta_pct,
        pace_status=pace_status,
        delay_minutes_p50=p50_delay,
        scheduled_arrival=propagation.arrival.scheduled_at,
        eta_p10=propagation.arrival.p10,
        eta_p50=propagation.arrival.p50,
        eta_p90=propagation.arrival.p90,
        risk_band=conn_eval.risk_band,
        connection_is_demo=connection_is_demo,
        is_in_fog_zone=is_in_fog_zone,
        is_custom=is_custom,
        drivers=drivers,
        sections=sections,
    )


def build_admin_fleet_response(repo: JourneyRepository) -> AdminFleetResponse:
    """Assemble the complete Admin Control Center fleet + weather response with a bounded TTL cache."""
    weather = get_active_weather(repo)
    custom_trains = repo.list_custom_fleet_trains()
    custom_sig = json.dumps(custom_trains, sort_keys=True, default=str)
    table_id = getattr(repo, "table_name", None) or type(repo).__name__
    cache_key = (
        table_id,
        weather.preset_id.value,
        weather.initial_delay_minutes,
        weather.disruption_factor,
        weather.simulate_stale,
        weather.visibility_km,
        weather.temperature_c,
        weather.updated_at.isoformat(),
        custom_sig,
    )

    now_mono = time.monotonic()
    with _FLEET_CACHE_LOCK:
        cached = _FLEET_CACHE.get(cache_key)
        if cached is not None:
            if (now_mono - cached[0]) < _FLEET_CACHE_TTL_SECONDS:
                _FLEET_CACHE.move_to_end(cache_key)
                return cached[1]
            _FLEET_CACHE.pop(cache_key, None)

    today = datetime.now(IST_OFFSET).date()
    fixture_routes = load_routes_fixture().get("routes", {})

    trains: list[FleetTrainStatus] = []
    seen_ids: set[str] = set()

    for train_id, route_meta in fixture_routes.items():
        if train_id in seen_ids:
            continue
        seen_ids.add(train_id)
        route = get_route_for_journey(
            train_id,
            route_meta["origin_station"],
            route_meta["destination_station"],
            today,
        )
        trains.append(_evaluate_fleet_train(route, weather, today, is_custom=False))

    for custom in custom_trains:
        cid = str(custom.get("train_id", "")).upper()
        if not cid or cid in seen_ids:
            continue
        seen_ids.add(cid)
        route = _custom_route_dict(custom, today)
        trains.append(_evaluate_fleet_train(route, weather, today, is_custom=True))

    moving_slow = sum(1 for t in trains if t.pace_status in (PaceStatus.SLOW, PaceStatus.FOG_CRAWL))
    threatened = sum(1 for t in trains if t.risk_band in (RiskBand.AT_RISK, RiskBand.HIGH_RISK))

    response = AdminFleetResponse(
        generated_at=datetime.now(timezone.utc),
        weather=weather,
        summary=AdminFleetSummary(
            total_trains=len(trains),
            moving_slow_count=moving_slow,
            threatened_connections_count=threatened,
        ),
        trains=trains,
    )

    with _FLEET_CACHE_LOCK:
        _FLEET_CACHE[cache_key] = (now_mono, response)
        _FLEET_CACHE.move_to_end(cache_key)
        while len(_FLEET_CACHE) > _MAX_FLEET_CACHE_ENTRIES:
            _FLEET_CACHE.popitem(last=False)

    return response


def add_custom_fleet_train(
    repo: JourneyRepository, req: FleetTrainCreateRequest
) -> AdminFleetResponse:
    """Validate and persist a new custom train into the Admin simulation fleet."""
    clean_id = req.train_id.strip().upper()
    fixture_routes = {k.upper(): v for k, v in (load_routes_fixture().get("routes", {})).items()}
    if clean_id in fixture_routes:
        raise FleetConflictError(
            f"Train '{clean_id}' already exists in canonical route fixtures."
        )

    existing = repo.get_custom_fleet_train(clean_id)
    if existing is not None and not req.overwrite:
        raise FleetConflictError(
            f"Custom train '{clean_id}' already exists. Set overwrite=true to replace it."
        )

    payload = req.model_dump(mode="json")
    # Validate station lookup / route assembly upfront before persisting to DynamoDB
    _custom_route_dict(payload, datetime.now(IST_OFFSET).date())

    repo.save_custom_fleet_train(clean_id, payload)
    invalidate_fleet_cache()
    return build_admin_fleet_response(repo)


def delete_custom_fleet_train_by_id(repo: JourneyRepository, train_id: str) -> AdminFleetResponse:
    """Delete a custom train or raise FleetConflictError (409) / FleetNotFoundError (404)."""
    clean_id = train_id.strip().upper()
    fixture_routes = {k.upper(): v for k, v in (load_routes_fixture().get("routes", {})).items()}
    if clean_id in fixture_routes:
        raise FleetConflictError(f"Canonical fixture train '{clean_id}' cannot be deleted.")

    deleted = repo.delete_custom_fleet_train(clean_id)
    if not deleted:
        raise FleetNotFoundError(f"Custom train '{clean_id}' was not found.")

    invalidate_fleet_cache()
    return build_admin_fleet_response(repo)


def resolve_custom_fleet_route(
    repo: JourneyRepository,
    train_id: str,
    origin_station: str,
    destination_station: str,
    journey_date: date,
) -> dict[str, Any] | None:
    """Find an Admin-added custom train matching a Passenger journey request using O(1) lookup."""
    clean_train = train_id.strip().upper()
    clean_orig = origin_station.strip().upper()
    clean_dest = destination_station.strip().upper()

    custom = repo.get_custom_fleet_train(clean_train)
    if not custom:
        return None

    route = _custom_route_dict(custom, journey_date)
    stops = route["stops"]
    orig_idx = next((i for i, s in enumerate(stops) if s["station_code"] == clean_orig), None)
    dest_idx = next((i for i, s in enumerate(stops) if s["station_code"] == clean_dest), None)
    if orig_idx is not None and dest_idx is not None and orig_idx < dest_idx:
        sliced_stops = stops[orig_idx : dest_idx + 1]
        sliced_sections = route["sections"][orig_idx:dest_idx]
        return {
            **route,
            "origin_station": clean_orig,
            "destination_station": clean_dest,
            "stops": sliced_stops,
            "sections": sliced_sections,
        }
    return None
