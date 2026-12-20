"""24-hour National Railway Schedule Engine (5,197 trains, 7,376 stations).

Evaluates real-time IST (or demo time-scrubbed) train activity across:
  - Day-of-week running masks ('days' Mon..Sun),
  - Multi-day overnight carry-over runs (Day 2 / Day 3+ trains still active today),
  - Hourly departure wave histograms (00:00..23:00 IST), and
  - Minute-to-minute en-route interpolation between consecutive scheduled stops.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import math
from typing import Any, Mapping, Sequence

from app.services.data_provider import (
    IST_OFFSET,
    RouteNotFoundError,
    load_national_stations,
    load_national_trains,
)

_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class ParsedStop:
    station_code: str
    station_name: str
    lat: float
    lng: float
    arr_min: int  # minutes from Day 1 00:00 IST
    dep_min: int  # minutes from Day 1 00:00 IST
    day_offset: int
    arr_hhmm: str | None
    dep_hhmm: str | None
    dwell_minutes: int
    is_fog_corridor: bool


@dataclass(frozen=True)
class ParsedNationalTrain:
    train_id: str
    train_name: str
    train_type: str
    days_mask: str  # 7-char string '1010100' (Mon=0..Sun=6)
    duration_minutes: int
    start_min: int
    end_min: int
    start_hour: int
    max_day_span: int
    origin_station: str
    destination_station: str
    scheduled_speed_kmh: int
    stops: tuple[ParsedStop, ...]


@dataclass(frozen=True)
class ActiveTrainSnapshot:
    train: ParsedNationalTrain
    departure_date_offset: int  # 0=started today, 1=started yesterday, etc.
    elapsed_minutes: int
    progress_pct: float
    current_stop_idx: int
    next_stop_idx: int
    current_lat: float
    current_lng: float
    current_station_code: str
    current_station_name: str
    next_station_code: str
    next_station_name: str
    current_segment: str
    segment_distance_km: float
    segment_runtime_minutes: float
    eta_next_stop_min: int
    is_newly_departed: bool
    scheduled_departure_hhmm: str
    scheduled_arrival_hhmm: str


@dataclass(frozen=True)
class LifecycleEvent:
    train_id: str
    train_name: str
    station_code: str
    time_hhmm: str
    event: str  # "SPAWNED" | "COMPLETED"


@dataclass(frozen=True)
class HourlyBucket:
    hour: int
    label: str
    departing_count: int
    active_en_route_count: int


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_hhmm(hhmm: str, day_num: int) -> int | None:
    if not hhmm or ":" not in hhmm:
        return None
    parts = hhmm.strip().split(":")
    if len(parts) < 2:
        return None
    try:
        hh = int(parts[0])
        mm = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    day_off = max(0, int(day_num) - 1)
    return day_off * 1440 + hh * 60 + mm


def _mins_to_hhmm(total_min: int) -> str:
    m = total_min % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def format_days_label(days_mask: str) -> str:
    if len(days_mask) != 7:
        return "Daily"
    if days_mask == "1111111":
        return "Daily"
    active = [_WEEKDAY_NAMES[i] for i, ch in enumerate(days_mask) if ch == "1"]
    return "·".join(active) if active else "Daily"


def _parse_train(raw: dict[str, Any], stations: list[dict[str, Any]]) -> ParsedNationalTrain | None:
    raw_stops = raw.get("stops") or []
    if len(raw_stops) < 2:
        return None

    dur_m = max(30, int(raw.get("durM") or 120))
    n = len(raw_stops)

    # First pass: collect known anchor minutes
    known_arr: list[int | None] = []
    known_dep: list[int | None] = []
    st_objs: list[dict[str, Any]] = []
    days_raw: list[int] = []

    for item in raw_stops:
        st_idx = int(item[0])
        if st_idx < 0 or st_idx >= len(stations):
            return None
        st = stations[st_idx]
        st_objs.append(st)
        day_val = max(1, int(item[3] or 1))
        days_raw.append(day_val)
        a_min = _parse_hhmm(str(item[1] or ""), day_val)
        d_min = _parse_hhmm(str(item[2] or ""), day_val)
        known_arr.append(a_min if a_min is not None else d_min)
        known_dep.append(d_min if d_min is not None else a_min)

    # Anchor start/end if endpoints are missing
    if known_arr[0] is None:
        if known_arr[-1] is not None:
            known_arr[0] = max(0, known_arr[-1] - dur_m)
            known_dep[0] = known_arr[0]
        else:
            known_arr[0] = 8 * 60
            known_dep[0] = 8 * 60

    if known_arr[-1] is None:
        known_arr[-1] = known_arr[0] + dur_m
        known_dep[-1] = known_arr[-1]

    # Ensure monotonic known anchors and interpolate missing intermediate times
    resolved_arr: list[int] = []
    resolved_dep: list[int] = []

    start_anchor = known_dep[0] if known_dep[0] is not None else known_arr[0]
    assert start_anchor is not None
    end_anchor = known_arr[-1]
    assert end_anchor is not None
    if end_anchor <= start_anchor:
        end_anchor = start_anchor + dur_m

    for idx in range(n):
        frac = idx / max(1, n - 1)
        fallback = round(start_anchor + (end_anchor - start_anchor) * frac)
        a = known_arr[idx] if known_arr[idx] is not None else fallback
        d = known_dep[idx] if known_dep[idx] is not None else a
        if idx > 0:
            prev_d = resolved_dep[idx - 1]
            while a < prev_d:
                a += 1440
            if d < a:
                d = a
            if a < prev_d + 1:
                a = prev_d + 1
                if d < a:
                    d = a
        else:
            if d < a:
                d = a
        resolved_arr.append(a)
        resolved_dep.append(d)

    total_km = 0.0
    for idx in range(1, n):
        total_km += _haversine_km(
            float(st_objs[idx - 1]["la"]),
            float(st_objs[idx - 1]["ln"]),
            float(st_objs[idx]["la"]),
            float(st_objs[idx]["ln"]),
        )
    total_hours = max(0.5, (resolved_arr[-1] - resolved_dep[0]) / 60.0)
    sched_speed = max(32, min(115, round(max(total_km, 25.0) / total_hours)))

    parsed_stops: list[ParsedStop] = []
    base_day = resolved_dep[0] // 1440
    for idx in range(n):
        st = st_objs[idx]
        a = resolved_arr[idx]
        d = resolved_dep[idx]
        dwell = 0 if (idx == 0 or idx == n - 1) else max(0, d - a)
        lat_val = float(st["la"])
        parsed_stops.append(
            ParsedStop(
                station_code=str(st["c"]).upper(),
                station_name=str(st["n"]),
                lat=lat_val,
                lng=float(st["ln"]),
                arr_min=a,
                dep_min=d,
                day_offset=max(0, (a // 1440) - base_day),
                arr_hhmm=None if idx == 0 else _mins_to_hhmm(a),
                dep_hhmm=None if idx == n - 1 else _mins_to_hhmm(d),
                dwell_minutes=dwell,
                is_fog_corridor=(lat_val >= 22.0 or (2 <= ((a // 60) % 24) <= 7)),
            )
        )

    days_mask = str(raw.get("days") or "1111111")
    if len(days_mask) != 7 or any(c not in "01" for c in days_mask):
        days_mask = "1111111"

    start_min = parsed_stops[0].dep_min
    end_min = parsed_stops[-1].arr_min
    return ParsedNationalTrain(
        train_id=str(raw["num"]).strip().upper(),
        train_name=str(raw["name"]).strip(),
        train_type=str(raw.get("type") or "Exp").strip(),
        days_mask=days_mask,
        duration_minutes=max(15, end_min - start_min),
        start_min=start_min,
        end_min=end_min,
        start_hour=(start_min % 1440) // 60,
        max_day_span=max(0, end_min // 1440),
        origin_station=parsed_stops[0].station_code,
        destination_station=parsed_stops[-1].station_code,
        scheduled_speed_kmh=sched_speed,
        stops=tuple(parsed_stops),
    )


class NationalScheduleIndex:
    """Pre-indexed full India schedule ready for fast minute-level & hourly queries."""

    def __init__(self, stations: list[dict[str, Any]], trains: tuple[ParsedNationalTrain, ...]):
        self.stations = stations
        self.trains = trains
        self.by_id: dict[str, ParsedNationalTrain] = {t.train_id: t for t in trains}
        self.station_by_code: dict[str, dict[str, Any]] = {
            str(s["c"]).upper(): s for s in stations if s.get("c")
        }


@lru_cache(maxsize=1)
def get_schedule_index() -> NationalScheduleIndex:
    stations = load_national_stations()
    raw_trains = load_national_trains()
    parsed: list[ParsedNationalTrain] = []
    for raw in raw_trains:
        item = _parse_train(raw, stations)
        if item is not None:
            parsed.append(item)
    return NationalScheduleIndex(stations=stations, trains=tuple(parsed))


def resolve_national_train_route(
    train_id: str,
    origin_station: str,
    destination_station: str,
    journey_date: date,
) -> dict[str, Any] | None:
    """Build a propagation-ready route dict from the 5,197-train India timetable."""
    idx = get_schedule_index()
    clean_train = train_id.strip().upper()
    train = idx.by_id.get(clean_train)
    if train is None:
        return None

    clean_orig = origin_station.strip().upper()
    clean_dest = destination_station.strip().upper()

    orig_pos = next((i for i, s in enumerate(train.stops) if s.station_code == clean_orig), None)
    dest_pos = next((i for i, s in enumerate(train.stops) if s.station_code == clean_dest), None)

    if orig_pos is None or dest_pos is None:
        raise RouteNotFoundError(
            f"Segment {clean_orig} -> {clean_dest} not found on train {clean_train}."
        )
    if orig_pos >= dest_pos:
        raise RouteNotFoundError(
            f"Invalid station order for train {clean_train}: {clean_orig} does not precede {clean_dest}."
        )

    sliced = train.stops[orig_pos : dest_pos + 1]
    base_min = sliced[0].dep_min
    base_day_midnight = datetime(
        journey_date.year, journey_date.month, journey_date.day, tzinfo=IST_OFFSET
    ) + timedelta(days=sliced[0].day_offset)
    day_zero_ist = datetime(
        journey_date.year, journey_date.month, journey_date.day, tzinfo=IST_OFFSET
    ) - timedelta(days=sliced[0].arr_min // 1440)
    del base_day_midnight

    resolved_stops: list[dict[str, Any]] = []
    sections: list[dict[str, Any]] = []

    for pos, st in enumerate(sliced):
        arr_utc = (day_zero_ist + timedelta(minutes=st.arr_min)).astimezone(timezone.utc)
        dep_utc = (day_zero_ist + timedelta(minutes=st.dep_min)).astimezone(timezone.utc)
        sec_rt = 0.0 if pos == 0 else max(1.0, float(st.arr_min - sliced[pos - 1].dep_min))
        dist = (
            0.0
            if pos == 0
            else max(
                2.0,
                round(
                    _haversine_km(sliced[pos - 1].lat, sliced[pos - 1].lng, st.lat, st.lng), 1
                ),
            )
        )
        resolved_stops.append(
            {
                "station_code": st.station_code,
                "station_name": st.station_name,
                "lat": st.lat,
                "lng": st.lng,
                "scheduled_arrival_hhmm": None if pos == 0 else _mins_to_hhmm(st.arr_min),
                "scheduled_departure_hhmm": None if pos == len(sliced) - 1 else _mins_to_hhmm(st.dep_min),
                "day_offset": max(0, (st.arr_min - base_min) // 1440),
                "dwell_minutes": 0 if (pos == 0 or pos == len(sliced) - 1) else st.dwell_minutes,
                "section_runtime_minutes": sec_rt,
                "is_major_stop": pos in (0, len(sliced) - 1) or st.dwell_minutes >= 2,
                "is_fog_corridor": st.is_fog_corridor,
                "is_disruption_prone": st.is_fog_corridor,
                "distance_km": dist,
                "scheduled_arrival": arr_utc,
                "scheduled_departure": dep_utc,
            }
        )
        if pos > 0:
            prev = sliced[pos - 1]
            sections.append(
                {
                    "section_id": f"{clean_train}_{prev.station_code}_{st.station_code}",
                    "from_station": prev.station_code,
                    "to_station": st.station_code,
                    "scheduled_runtime_minutes": sec_rt,
                    "min_runtime_minutes": max(1.0, round(sec_rt * 0.85, 1)),
                    "max_runtime_minutes": max(sec_rt * 1.4, sec_rt + 45.0),
                    "historical_median_runtime_minutes": sec_rt,
                    "distance_km": dist,
                    "is_disruption_prone": prev.is_fog_corridor or st.is_fog_corridor,
                    "is_fog_corridor": prev.is_fog_corridor or st.is_fog_corridor,
                }
            )

    return {
        "train_id": train.train_id,
        "train_name": train.train_name,
        "train_type": train.train_type,
        "origin_station": clean_orig,
        "destination_station": clean_dest,
        "journey_date": journey_date,
        "source_name": "DataMeet India Railways Timetable",
        "stops": resolved_stops,
        "sections": sections,
    }


def parse_reference_ist(sim_time_iso: str | None = None) -> datetime:
    """Resolve current IST timestamp or a validated demo scrubber timestamp."""
    if not sim_time_iso or not sim_time_iso.strip():
        return datetime.now(IST_OFFSET)
    dt = datetime.fromisoformat(sim_time_iso.strip())
    if dt.tzinfo is None or dt.utcoffset() is None:
        dt = dt.replace(tzinfo=IST_OFFSET)
    return dt.astimezone(IST_OFFSET)


def evaluate_active_national_trains(
    ref_ist: datetime,
    *,
    lifecycle_window_minutes: int = 15,
) -> tuple[list[ActiveTrainSnapshot], list[LifecycleEvent]]:
    """Return active EN_ROUTE trains at ref_ist plus recently SPAWNED / COMPLETED lifecycle events."""
    idx = get_schedule_index()
    weekday = ref_ist.weekday()  # 0=Mon..6=Sun
    now_min = ref_ist.hour * 60 + ref_ist.minute
    snapshots: list[ActiveTrainSnapshot] = []
    events: list[LifecycleEvent] = []

    for train in idx.trains:
        for d_off in range(0, train.max_day_span + 1):
            dep_wd = (weekday - d_off) % 7
            if train.days_mask[dep_wd] != "1":
                continue

            elapsed = now_min + d_off * 1440

            # Check if train just completed & left the active map within the recent window
            if 0 < (elapsed - train.end_min) <= lifecycle_window_minutes:
                events.append(
                    LifecycleEvent(
                        train_id=train.train_id,
                        train_name=train.train_name,
                        station_code=train.destination_station,
                        time_hhmm=_mins_to_hhmm(train.end_min),
                        event="COMPLETED",
                    )
                )

            if not (train.start_min <= elapsed <= train.end_min):
                continue

            is_new = 0 <= (elapsed - train.start_min) <= lifecycle_window_minutes
            if is_new:
                events.append(
                    LifecycleEvent(
                        train_id=train.train_id,
                        train_name=train.train_name,
                        station_code=train.origin_station,
                        time_hhmm=_mins_to_hhmm(train.start_min),
                        event="SPAWNED",
                    )
                )

            stops = train.stops
            cur_idx = 0
            nxt_idx = 1
            for s_i in range(len(stops) - 1):
                if stops[s_i].arr_min <= elapsed <= stops[s_i + 1].arr_min:
                    cur_idx = s_i
                    nxt_idx = s_i + 1
                    break
            else:
                cur_idx = len(stops) - 2
                nxt_idx = len(stops) - 1

            s_a = stops[cur_idx]
            s_b = stops[nxt_idx]
            seg_start = max(s_a.dep_min, s_a.arr_min)
            seg_end = max(seg_start + 1, s_b.arr_min)
            if elapsed <= seg_start:
                local_t = 0.0
            else:
                local_t = max(0.0, min(1.0, (elapsed - seg_start) / (seg_end - seg_start)))

            cur_lat = s_a.lat + (s_b.lat - s_a.lat) * local_t
            cur_lng = s_a.lng + (s_b.lng - s_a.lng) * local_t
            progress_pct = max(
                0.0,
                min(100.0, ((elapsed - train.start_min) / max(1, train.duration_minutes)) * 100.0),
            )
            dist_km = _haversine_km(s_a.lat, s_a.lng, s_b.lat, s_b.lng)

            snapshots.append(
                ActiveTrainSnapshot(
                    train=train,
                    departure_date_offset=d_off,
                    elapsed_minutes=elapsed,
                    progress_pct=round(progress_pct, 1),
                    current_stop_idx=cur_idx,
                    next_stop_idx=nxt_idx,
                    current_lat=round(cur_lat, 4),
                    current_lng=round(cur_lng, 4),
                    current_station_code=s_a.station_code,
                    current_station_name=s_a.station_name,
                    next_station_code=s_b.station_code,
                    next_station_name=s_b.station_name,
                    current_segment=f"{s_a.station_code} - {s_b.station_code}",
                    segment_distance_km=round(dist_km, 1),
                    segment_runtime_minutes=float(seg_end - s_a.arr_min),
                    eta_next_stop_min=max(0, s_b.arr_min - elapsed),
                    is_newly_departed=is_new,
                    scheduled_departure_hhmm=_mins_to_hhmm(train.start_min),
                    scheduled_arrival_hhmm=_mins_to_hhmm(train.end_min),
                )
            )
            break

    return snapshots, events


def compute_hourly_schedule(ref_ist: datetime) -> dict[str, Any]:
    """Compute 24-hour departure wave histogram + active/scheduled counts for today's weekday."""
    idx = get_schedule_index()
    weekday = ref_ist.weekday()

    departing_by_hour = [0] * 24
    active_by_hour = [0] * 24
    scheduled_today_total = 0

    for train in idx.trains:
        if train.days_mask[weekday] == "1":
            scheduled_today_total += 1
            departing_by_hour[train.start_hour] += 1

        # Sample active occupancy at hh:30 for each hour across Day-0..max_day_span
        for h in range(24):
            sample_min = h * 60 + 30
            for d_off in range(0, train.max_day_span + 1):
                if train.days_mask[(weekday - d_off) % 7] != "1":
                    continue
                if train.start_min <= (sample_min + d_off * 1440) <= train.end_min:
                    active_by_hour[h] += 1
                    break

    active_now, lifecycle_events = evaluate_active_national_trains(ref_ist)
    buckets = [
        HourlyBucket(
            hour=h,
            label=f"{h:02d}:00",
            departing_count=departing_by_hour[h],
            active_en_route_count=active_by_hour[h],
        )
        for h in range(24)
    ]

    return {
        "reference_time_ist": ref_ist,
        "weekday": _WEEKDAY_NAMES[weekday],
        "weekday_index": weekday,
        "total_timetable_trains": len(idx.trains),
        "scheduled_today_count": scheduled_today_total,
        "active_now_count": len(active_now),
        "departing_this_hour": departing_by_hour[ref_ist.hour],
        "buckets": buckets,
        "active_snapshots": active_now,
        "lifecycle_events": lifecycle_events,
    }


def find_nearest_station_on_route(
    train_id: str,
    lat: float,
    lng: float,
    *,
    max_distance_km: float = 35.0,
) -> tuple[str, str, float] | None:
    """Snap coordinates to the nearest station on a train (discards raw GPS coords after match)."""
    idx = get_schedule_index()
    clean_train = train_id.strip().upper()
    train = idx.by_id.get(clean_train)
    best: tuple[str, str, float] | None = None

    if train is not None:
        for st in train.stops:
            d = _haversine_km(lat, lng, st.lat, st.lng)
            if best is None or d < best[2]:
                best = (st.station_code, st.station_name, round(d, 2))
    else:
        for st in idx.stations:
            d = _haversine_km(lat, lng, float(st["la"]), float(st["ln"]))
            if best is None or d < best[2]:
                best = (str(st["c"]).upper(), str(st["n"]), round(d, 2))

    if best is None or best[2] > max_distance_km:
        return None
    return best


def resolve_live_schedule_anchor(
    stops: Sequence[Mapping[str, Any]],
    *,
    delay_minutes: int = 0,
    now_utc: datetime | None = None,
) -> str | None:
    """Return the latest intermediate station passed at ``now_utc`` for an active run.

    Uses the train's scheduled stop timestamps shifted by ``delay_minutes`` so that
    only journeys currently en-route (between origin and destination) re-anchor
    downstream propagation; future or already-completed journeys return ``None``.
    """
    if len(stops) < 3:
        return None

    ref_utc = (
        now_utc.astimezone(timezone.utc)
        if now_utc is not None
        else datetime.now(timezone.utc)
    )
    effective_sched_now = ref_utc - timedelta(minutes=max(0, int(delay_minutes)))

    first_dep = stops[0].get("scheduled_departure") or stops[0].get("scheduled_arrival")
    last_arr = stops[-1].get("scheduled_arrival") or stops[-1].get("scheduled_departure")
    if not isinstance(first_dep, datetime) or not isinstance(last_arr, datetime):
        return None

    if not (first_dep.astimezone(timezone.utc) <= effective_sched_now < last_arr.astimezone(timezone.utc)):
        return None

    matched_idx = 0
    for idx in range(1, len(stops) - 1):
        stop_arr = stops[idx].get("scheduled_arrival") or stops[idx].get("scheduled_departure")
        if isinstance(stop_arr, datetime) and stop_arr.astimezone(timezone.utc) <= effective_sched_now:
            matched_idx = idx

    if matched_idx <= 0:
        return None
    return str(stops[matched_idx]["station_code"]).upper()
