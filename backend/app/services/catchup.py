"""Downstream catch-up stop and later alternative train estimator.

Uses only RailETA's predicted station ETAs (conservative P10 earliest arrival),
haversine station coordinates with a rough road-distance factor, and the local
5,197-train schedule index. Performs zero external network calls and never claims
live road-traffic accuracy.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from app.schemas import JourneyPlanResponse, SourceType

_IST = timezone(timedelta(hours=5, minutes=30))
_EARTH_RADIUS_KM = 6371.0
DEFAULT_ROAD_DISTANCE_FACTOR = 1.25
DEFAULT_AVG_ROAD_KMH = 40.0
DEFAULT_STATION_BUFFER_MINUTES = 15


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS-84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _resolve_origin_index(journey: JourneyPlanResponse, missed_station_code: str | None) -> int:
    if missed_station_code:
        target = missed_station_code.strip().upper()
        for idx, section in enumerate(journey.sections):
            if section.station_code.strip().upper() == target:
                return idx
    return 0


def _train_runs_on_origin_date(days_mask: str, origin_date_weekday: int) -> bool:
    if not days_mask or len(days_mask) != 7 or any(ch not in ("0", "1") for ch in days_mask):
        return True
    return days_mask[origin_date_weekday] == "1"


def find_later_same_corridor_trains(
    from_station_code: str,
    to_station_code: str,
    after_utc: datetime,
    *,
    exclude_train_id: str | None = None,
    max_results: int = 2,
) -> list[dict[str, Any]]:
    """Find later trains from ``from_station_code`` to ``to_station_code``.

    Strictly prefers **same-day** IST departures after ``after_utc`` before falling
    back to next-day departures. Returns an empty list if the schedule index is
    unavailable or no matching train exists.
    """
    clean_from = from_station_code.strip().upper()
    clean_to = to_station_code.strip().upper()
    if not clean_from or not clean_to or clean_from == clean_to:
        return []

    clean_exclude = (exclude_train_id or "").strip().upper()
    after_ist = after_utc.astimezone(_IST)
    after_date = after_ist.date()

    try:
        from app.services.schedule_engine import get_schedule_index

        index = get_schedule_index()
    except Exception:
        return []

    same_day_hits: list[tuple[datetime, dict[str, Any]]] = []
    next_day_hits: list[tuple[datetime, dict[str, Any]]] = []

    for train in index.trains:
        if train.train_id.strip().upper() == clean_exclude:
            continue

        from_stop = None
        to_stop = None
        from_idx = -1
        for i, stop in enumerate(train.stops):
            code = stop.station_code.upper()
            if from_stop is None and code == clean_from:
                from_stop = stop
                from_idx = i
            elif from_stop is not None and i > from_idx and code == clean_to:
                to_stop = stop
                break

        if from_stop is None or to_stop is None:
            continue

        dep_hhmm = from_stop.dep_hhmm or from_stop.arr_hhmm
        if not dep_hhmm or ":" not in dep_hhmm:
            continue
        try:
            dep_h, dep_m = (int(part) for part in dep_hhmm.split(":", 1))
        except ValueError:
            continue

        duration_min = max(1, to_stop.arr_min - from_stop.dep_min)
        candidate_base = {
            "train_id": train.train_id,
            "train_name": train.train_name,
            "from_station": clean_from,
            "to_station": clean_to,
            "departs_ist": dep_hhmm,
            "duration_minutes": duration_min,
        }

        # Check today (same-day preferred) and tomorrow.
        for day_delta in (0, 1):
            dep_date = after_date + timedelta(days=day_delta)
            dep_ist = datetime(dep_date.year, dep_date.month, dep_date.day, dep_h, dep_m, tzinfo=_IST)
            if dep_ist <= after_ist:
                continue
            origin_date = dep_date - timedelta(days=from_stop.day_offset)
            if not _train_runs_on_origin_date(train.days_mask, origin_date.weekday()):
                continue
            entry = {**candidate_base, "same_day": day_delta == 0}
            if day_delta == 0:
                same_day_hits.append((dep_ist, entry))
            else:
                next_day_hits.append((dep_ist, entry))
            break

    same_day_hits.sort(key=lambda item: (item[0], item[1]["duration_minutes"], item[1]["train_id"]))
    next_day_hits.sort(key=lambda item: (item[0], item[1]["duration_minutes"], item[1]["train_id"]))

    ordered = same_day_hits + next_day_hits
    return [entry for _, entry in ordered[:max_results]]


def find_catchup_options(
    journey: JourneyPlanResponse,
    *,
    missed_station_code: str | None = None,
    now: datetime | None = None,
    avg_road_kmh: float = DEFAULT_AVG_ROAD_KMH,
    road_distance_factor: float = DEFAULT_ROAD_DISTANCE_FACTOR,
    station_buffer_minutes: int = DEFAULT_STATION_BUFFER_MINUTES,
    max_results: int = 2,
    include_alternatives: bool = True,
) -> dict[str, Any]:
    """Return structured catch-up stop **and** later alternative-train facts.

    Compares rough road travel time (straight-line distance × ``road_distance_factor``
    at ``avg_road_kmh`` plus ``station_buffer_minutes``) against each downstream stop's
    **P10 earliest predicted arrival** so optimistic delays never produce false hope.
    Also looks up later trains from the missed stop to the journey destination
    (preferring same-day departures).
    """
    if avg_road_kmh <= 0:
        raise ValueError("avg_road_kmh must be positive")
    if road_distance_factor < 1.0:
        raise ValueError("road_distance_factor must be >= 1.0")
    if station_buffer_minutes < 0:
        raise ValueError("station_buffer_minutes must be >= 0")

    base: dict[str, Any] = {
        "train": journey.train_id,
        "simulated": journey.source.type == SourceType.SIMULATED,
        "data_source": journey.source.type.value,
    }

    sections = journey.sections
    if len(sections) < 2:
        return {"kind": "no_catchup_data", "missed_station": journey.origin_station, **base}

    origin_idx = _resolve_origin_index(journey, missed_station_code)
    origin = sections[origin_idx]
    base["missed_station"] = origin.station_code
    base["missed_station_name"] = origin.station_name

    if origin.lat is None or origin.lng is None or origin_idx >= len(sections) - 1:
        return {"kind": "no_catchup_data", **base}

    wall_now = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    if now is None and origin.predicted_p50 < wall_now:
        # Simulated/historical fixtures may sit in the past relative to wall clock;
        # anchor right when the passenger just missed the train at the origin stop.
        reference_time = origin.predicted_p50
        relative_to_origin = True
    else:
        reference_time = wall_now
        relative_to_origin = False

    candidates: list[dict[str, Any]] = []
    best_unreachable: dict[str, Any] | None = None
    skipped_missing_coords = 0

    for idx in range(origin_idx + 1, len(sections)):
        stop = sections[idx]
        if stop.lat is None or stop.lng is None:
            skipped_missing_coords += 1
            continue

        straight_km = haversine_km(origin.lat, origin.lng, stop.lat, stop.lng)
        est_road_km = round(straight_km * road_distance_factor, 1)
        est_road_minutes = max(1, math.ceil((est_road_km / avg_road_kmh) * 60.0))
        needed_minutes = est_road_minutes + station_buffer_minutes
        train_wait_p10_minutes = math.floor(
            (stop.predicted_p10 - reference_time).total_seconds() / 60.0
        )
        margin_minutes = train_wait_p10_minutes - needed_minutes
        stops_ahead = idx - origin_idx

        stop_entry = {
            "station_code": stop.station_code,
            "station_name": stop.station_name,
            "stops_ahead": stops_ahead,
            "est_road_km": est_road_km,
            "est_road_minutes": est_road_minutes,
            "train_eta_p10_ist": stop.predicted_p10.astimezone(_IST).strftime("%H:%M"),
            "margin_minutes": margin_minutes,
            "berth_risk": "HIGH" if stops_ahead >= 2 else "LOW",
        }

        if margin_minutes >= 0:
            candidates.append(stop_entry)
            if len(candidates) >= max_results:
                break
        elif best_unreachable is None or margin_minutes > best_unreachable["margin_minutes"]:
            best_unreachable = stop_entry

    alternative_trains: list[dict[str, Any]] = []
    if include_alternatives:
        alternative_trains = find_later_same_corridor_trains(
            origin.station_code,
            journey.destination_station,
            reference_time,
            exclude_train_id=journey.train_id,
            max_results=2,
        )

    if not candidates:
        if skipped_missing_coords == (len(sections) - 1 - origin_idx):
            return {"kind": "no_catchup_data", "alternative_trains": alternative_trains, **base}
        result: dict[str, Any] = {
            "kind": "no_catchup",
            "relative_to_origin": relative_to_origin,
            "estimate_disclaimer": True,
            "alternative_trains": alternative_trains,
            **base,
        }
        if best_unreachable is not None:
            result["next_closest_stop"] = best_unreachable
        return result

    return {
        "kind": "catch_up",
        "options": candidates,
        "alternative_trains": alternative_trains,
        "relative_to_origin": relative_to_origin,
        "estimate_disclaimer": True,
        "no_show_warning": candidates[0]["stops_ahead"] >= 2,
        **base,
    }
