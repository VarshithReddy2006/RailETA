"""Track Congestion & Headway Conflict Analyzer (ML/Baseline Delay Overlap).

Integrates existing section predictor (predictor.py: SectionContext + predict_section)
with the 5,197-train 24h schedule engine and 25-zone geo-weather grid to detect
track sections where >= 2 trains' propagated occupancy windows converge within a
tight headway (<= 12 minutes).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import threading
import time
from typing import Any

from app.ml.predictor import SectionContext, predict_section
from app.schemas import AdminWeatherConfig, ScenarioPresetId
from app.services.data_provider import IST_OFFSET
from app.services.geo_weather_service import (
    WeatherGridSnapshot,
    get_weather_grid,
    resolve_effective_train_weather,
)
from app.services.schedule_engine import ActiveTrainSnapshot, evaluate_active_national_trains

_HOTSPOT_CACHE_TTL_SECONDS = 30.0
_HOTSPOT_LOCK = threading.Lock()
_HOTSPOT_CACHE: dict[str, tuple[float, list["CongestionHotspot"]]] = {}


def invalidate_congestion_cache() -> None:
    with _HOTSPOT_LOCK:
        _HOTSPOT_CACHE.clear()


@dataclass(frozen=True)
class CongestionHotspot:
    section_key: str
    from_station: str
    to_station: str
    from_name: str
    to_name: str
    midpoint_lat: float
    midpoint_lng: float
    overlapping_trains: int
    train_ids: tuple[str, ...]
    min_headway_minutes: int
    cascade_delay_minutes: int
    severity: str  # "SEVERE" | "MODERATE"
    weather_summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_key": self.section_key,
            "from_station": self.from_station,
            "to_station": self.to_station,
            "from_name": self.from_name,
            "to_name": self.to_name,
            "midpoint_lat": self.midpoint_lat,
            "midpoint_lng": self.midpoint_lng,
            "overlapping_trains": self.overlapping_trains,
            "train_ids": list(self.train_ids),
            "min_headway_minutes": self.min_headway_minutes,
            "cascade_delay_minutes": self.cascade_delay_minutes,
            "severity": self.severity,
            "weather_summary": self.weather_summary,
        }


@dataclass(frozen=True)
class TrainCongestionEvaluation:
    headway_gap_minutes: int | None
    congestion_severity: str  # "NONE" | "MODERATE" | "SEVERE"
    cascade_delay_minutes: int
    predicted_segment_p50: float
    predicted_segment_p90: float
    weather_summary: str
    weather_preset: ScenarioPresetId
    disruption_factor: float
    zone_delay_minutes: int


def analyze_fleet_congestion(
    snapshots: list[ActiveTrainSnapshot],
    *,
    ref_ist: datetime,
    grid: WeatherGridSnapshot,
    admin_override: AdminWeatherConfig | None = None,
    use_admin_override: bool = False,
    headway_threshold_minutes: int = 12,
) -> tuple[dict[str, TrainCongestionEvaluation], list[CongestionHotspot]]:
    """Predict propagated section occupancy windows and identify congested segments."""
    if not snapshots:
        return {}, []

    # Group trains sharing each directional segment or adjacent station pair
    by_section: dict[str, list[tuple[ActiveTrainSnapshot, float, TrainCongestionEvaluation]]] = defaultdict(list)
    per_train_base: dict[str, tuple[str, float, TrainCongestionEvaluation]] = {}

    for snap in snapshots:
        zone, eff_preset, eff_factor, zone_delay = resolve_effective_train_weather(
            grid=grid,
            lat=snap.current_lat,
            lng=snap.current_lng,
            admin_override=admin_override,
            use_admin_override=use_admin_override,
        )
        is_fog = eff_preset in (ScenarioPresetId.WINTER_FOG, ScenarioPresetId.SEVERE_FOG)
        ctx = SectionContext(
            section_id=f"{snap.train.train_id}_{snap.current_station_code}_{snap.next_station_code}",
            from_station=snap.current_station_code,
            to_station=snap.next_station_code,
            scheduled_runtime_minutes=max(2.0, snap.segment_runtime_minutes),
            train_type=snap.train.train_type,
            departure_hour=ref_ist.hour,
            day_of_week=ref_ist.weekday(),
            month=ref_ist.month,
            current_delay_minutes=float(zone_delay),
            disruption_factor=eff_factor,
            is_disruption_prone=is_fog,
            is_fog_corridor=is_fog,
            is_stale=bool(admin_override.simulate_stale) if (use_admin_override and admin_override) else False,
        )
        pred = predict_section(ctx)
        # Projected exit/arrival offset from ref_ist (minutes)
        extra_runtime = max(0.0, pred.runtime_p50_minutes - snap.segment_runtime_minutes)
        proj_arrival_min = snap.elapsed_minutes + snap.eta_next_stop_min + extra_runtime

        base_eval = TrainCongestionEvaluation(
            headway_gap_minutes=None,
            congestion_severity="NONE",
            cascade_delay_minutes=0,
            predicted_segment_p50=round(pred.runtime_p50_minutes, 1),
            predicted_segment_p90=round(pred.runtime_p90_minutes, 1),
            weather_summary=(
                admin_override.weather_summary
                if (use_admin_override and admin_override is not None)
                else zone.summary
            ),
            weather_preset=eff_preset,
            disruption_factor=eff_factor,
            zone_delay_minutes=zone_delay,
        )
        sec_key = f"{snap.current_station_code}-{snap.next_station_code}"
        per_train_base[snap.train.train_id] = (sec_key, proj_arrival_min, base_eval)
        by_section[sec_key].append((snap, proj_arrival_min, base_eval))

    hotspots: list[CongestionHotspot] = []
    train_evals: dict[str, TrainCongestionEvaluation] = {
        tid: entry[2] for tid, entry in per_train_base.items()
    }

    for sec_key, members in by_section.items():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda item: item[1])
        gaps = [max(0, round(ordered[i + 1][1] - ordered[i][1])) for i in range(len(ordered) - 1)]
        min_gap = min(gaps)
        if min_gap > headway_threshold_minutes:
            continue

        count = len(ordered)
        severe = min_gap <= 6 or count >= 4
        severity = "SEVERE" if severe else "MODERATE"
        cascade = min(28, 6 + max(0, count - 1) * 3 + (4 if severe else 0))

        first_snap = ordered[0][0]
        s_a = first_snap.train.stops[first_snap.current_stop_idx]
        s_b = first_snap.train.stops[first_snap.next_stop_idx]
        mid_lat = round((s_a.lat + s_b.lat) / 2.0, 4)
        mid_lng = round((s_a.lng + s_b.lng) / 2.0, 4)

        hotspots.append(
            CongestionHotspot(
                section_key=sec_key,
                from_station=first_snap.current_station_code,
                to_station=first_snap.next_station_code,
                from_name=first_snap.current_station_name,
                to_name=first_snap.next_station_name,
                midpoint_lat=mid_lat,
                midpoint_lng=mid_lng,
                overlapping_trains=count,
                train_ids=tuple(m[0].train.train_id for m in ordered[:8]),
                min_headway_minutes=min_gap,
                cascade_delay_minutes=cascade,
                severity=severity,
                weather_summary=ordered[0][2].weather_summary,
            )
        )

        for snap, _, old_eval in ordered:
            train_evals[snap.train.train_id] = TrainCongestionEvaluation(
                headway_gap_minutes=min_gap,
                congestion_severity=severity,
                cascade_delay_minutes=cascade,
                predicted_segment_p50=round(old_eval.predicted_segment_p50 + cascade, 1),
                predicted_segment_p90=round(old_eval.predicted_segment_p90 + cascade * 1.3, 1),
                weather_summary=old_eval.weather_summary,
                weather_preset=old_eval.weather_preset,
                disruption_factor=old_eval.disruption_factor,
                zone_delay_minutes=old_eval.zone_delay_minutes,
            )

    hotspots.sort(key=lambda h: (0 if h.severity == "SEVERE" else 1, -h.overlapping_trains, h.min_headway_minutes))
    return train_evals, hotspots


def get_route_fog_congestion_cascade(
    repo: Any,
    section_pairs: set[tuple[str, str]],
) -> int:
    """Return congestion cascade minutes on foggy/disrupted corridors intersecting a passenger route."""
    if not section_pairs:
        return 0

    table_key = getattr(repo, "table_name", None) or "default"
    now_mono = time.monotonic()
    with _HOTSPOT_LOCK:
        cached = _HOTSPOT_CACHE.get(table_key)
        if cached is not None and (now_mono - cached[0]) < _HOTSPOT_CACHE_TTL_SECONDS:
            hotspots = cached[1]
        else:
            hotspots = None

    if hotspots is None:
        ref_ist = datetime.now(IST_OFFSET)
        snaps, _ = evaluate_active_national_trains(ref_ist)
        grid = get_weather_grid(repo)
        _, hotspots = analyze_fleet_congestion(snaps, ref_ist=ref_ist, grid=grid)
        with _HOTSPOT_LOCK:
            _HOTSPOT_CACHE[table_key] = (now_mono, hotspots)

    max_cascade = 0
    for hs in hotspots:
        if (hs.from_station, hs.to_station) in section_pairs and "Fog" in hs.weather_summary:
            max_cascade = max(max_cascade, hs.cascade_delay_minutes)
    return max_cascade
