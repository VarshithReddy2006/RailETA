"""Data ingestion, canonical normalization, freshness policy, and fixture loaders (Owner: Trishank)."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from app.schemas import (
    CanonicalUpdate,
    FreshnessStatus,
    SourceProvenance,
    SourceType,
    TrainUpdatesResponse,
    TransferConfigResponse,
    TransferSource,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "data" / "fixtures"
DEFAULT_FRESHNESS_THRESHOLD_MINUTES = 15
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))


class DataProviderError(Exception):
    """Base error for data provider and fixture operations."""


class RecordValidationError(DataProviderError):
    """Raised when an incoming update record is malformed or contradictory."""


class TimestampOrderError(RecordValidationError):
    """Raised when ``observed_at`` is later than ``retrieved_at``."""


class RouteNotFoundError(DataProviderError):
    """Raised when a train or origin-destination segment is not present in fixtures."""


def get_freshness_threshold_minutes(override: int | None = None) -> int:
    """Return configured freshness threshold in minutes (default: 15)."""
    if override is not None:
        if override <= 0:
            raise RecordValidationError("freshness_threshold_minutes must be positive.")
        return override

    raw = os.getenv("FRESHNESS_THRESHOLD_MINUTES", str(DEFAULT_FRESHNESS_THRESHOLD_MINUTES))
    try:
        value = int(raw)
    except ValueError as exc:
        raise RecordValidationError(f"Invalid FRESHNESS_THRESHOLD_MINUTES: {raw!r}") from exc
    if value <= 0:
        raise RecordValidationError("FRESHNESS_THRESHOLD_MINUTES must be positive.")
    return value


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise RecordValidationError(f"{field_name} must be timezone-aware (ISO-8601 with offset).")
    return dt.astimezone(timezone.utc)


def _dedupe_flags(flags: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for flag in flags:
        cleaned = flag.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return ordered


def normalize_update(
    raw: Mapping[str, Any],
    *,
    retrieved_at: datetime | None = None,
    freshness_threshold_minutes: int | None = None,
) -> CanonicalUpdate:
    """Validate and normalize a raw status update into a UTC CanonicalUpdate.

    Rejects malformed, naive-timestamp, or contradictory records rather than
    silently coercing them. Preserves source_type and attaches STALE / SIMULATED_INPUT
    flags according to policy.
    """
    if not isinstance(raw, Mapping):
        raise RecordValidationError("Update record must be a mapping/JSON object.")

    payload = dict(raw)
    if "retrieved_at" not in payload or payload["retrieved_at"] is None:
        if retrieved_at is not None:
            payload["retrieved_at"] = _ensure_utc(retrieved_at, "retrieved_at")
        else:
            payload["retrieved_at"] = datetime.now(timezone.utc)

    try:
        update = CanonicalUpdate.model_validate(payload)
    except ValidationError as exc:
        raise RecordValidationError(f"Malformed update record: {exc}") from exc

    if update.observed_at > update.retrieved_at:
        raise TimestampOrderError(
            "Contradictory update timestamps: observed_at cannot be later than retrieved_at."
        )

    if update.scheduled_arrival is not None and update.actual_or_reported_arrival is not None:
        computed_delay = round(
            (update.actual_or_reported_arrival - update.scheduled_arrival).total_seconds() / 60.0
        )
        if abs(computed_delay - update.delay_minutes) > 5:
            raise RecordValidationError(
                f"Contradictory delay_minutes ({update.delay_minutes}) vs arrival delta ({computed_delay})."
            )

    threshold = get_freshness_threshold_minutes(freshness_threshold_minutes)
    flags = list(update.quality_flags)

    if update.source_type == SourceType.SIMULATED:
        flags.append("SIMULATED_INPUT")
    else:
        age_minutes = (update.retrieved_at - update.observed_at).total_seconds() / 60.0
        if age_minutes > threshold:
            flags.append("STALE")

    return update.model_copy(update={"quality_flags": _dedupe_flags(flags)})


def compute_source_provenance(
    updates: list[CanonicalUpdate],
    *,
    source_type: SourceType | None = None,
    source_name: str | None = None,
    retrieved_at: datetime | None = None,
    freshness_threshold_minutes: int | None = None,
) -> SourceProvenance:
    """Derive response-level SourceProvenance and freshness status from normalized updates."""
    ref_retrieved = (
        _ensure_utc(retrieved_at, "retrieved_at")
        if retrieved_at is not None
        else datetime.now(timezone.utc)
    )

    if source_type == SourceType.SIMULATED:
        latest_sim = max(updates, key=lambda u: u.observed_at) if updates else None
        return SourceProvenance(
            type=SourceType.SIMULATED,
            name=source_name or (latest_sim.source_name if latest_sim else "RailETA Scenario Simulator"),
            observed_at=None,
            retrieved_at=ref_retrieved,
            freshness=FreshnessStatus.NOT_APPLICABLE,
            age_minutes=None,
        )

    if not updates:
        return SourceProvenance(
            type=source_type or SourceType.HISTORICAL,
            name=source_name or "RailETA Scheduled Timetable",
            observed_at=None,
            retrieved_at=ref_retrieved,
            freshness=FreshnessStatus.UNAVAILABLE,
            age_minutes=None,
        )

    latest = max(updates, key=lambda u: u.observed_at)
    if latest.source_type == SourceType.SIMULATED:
        return SourceProvenance(
            type=SourceType.SIMULATED,
            name=source_name or latest.source_name,
            observed_at=None,
            retrieved_at=ref_retrieved,
            freshness=FreshnessStatus.NOT_APPLICABLE,
            age_minutes=None,
        )

    if latest.observed_at > ref_retrieved:
        raise TimestampOrderError(
            "Contradictory provenance: latest observed_at is later than retrieved_at."
        )

    threshold = get_freshness_threshold_minutes(freshness_threshold_minutes)
    age_minutes = round((ref_retrieved - latest.observed_at).total_seconds() / 60.0, 2)
    is_stale = age_minutes > threshold or "STALE" in latest.quality_flags

    return SourceProvenance(
        type=source_type or latest.source_type,
        name=source_name or latest.source_name,
        observed_at=latest.observed_at,
        retrieved_at=ref_retrieved,
        freshness=FreshnessStatus.STALE if is_stale else FreshnessStatus.FRESH,
        age_minutes=age_minutes,
    )


def load_csv_updates(
    csv_path: Path,
    *,
    freshness_threshold_minutes: int | None = None,
) -> list[CanonicalUpdate]:
    """Load and normalize canonical updates from a CSV fixture file."""
    if not csv_path.exists():
        raise DataProviderError(f"CSV update fixture not found: {csv_path}")

    updates: list[CanonicalUpdate] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row_num, row in enumerate(reader, start=2):
            raw_flags = row.get("quality_flags") or ""
            flags = [f.strip() for f in raw_flags.split(";") if f.strip()]
            record: dict[str, Any] = {
                "train_id": row.get("train_id"),
                "station_code": row.get("station_code"),
                "observed_at": row.get("observed_at"),
                "scheduled_arrival": row.get("scheduled_arrival") or None,
                "actual_or_reported_arrival": row.get("actual_or_reported_arrival") or None,
                "delay_minutes": row.get("delay_minutes"),
                "source_type": row.get("source_type"),
                "source_name": row.get("source_name"),
                "retrieved_at": row.get("retrieved_at") or None,
                "quality_flags": flags,
            }
            try:
                updates.append(
                    normalize_update(
                        record,
                        freshness_threshold_minutes=freshness_threshold_minutes,
                    )
                )
            except RecordValidationError as exc:
                raise RecordValidationError(f"Invalid CSV row {row_num}: {exc}") from exc
    return updates


@lru_cache(maxsize=1)
def load_routes_fixture() -> dict[str, Any]:
    """Load canonical route schedules and station transfer configs from routes.json."""
    path = FIXTURES_DIR / "routes.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_scenarios_fixture() -> dict[str, Any]:
    """Load demo scenario presets from scenarios.json."""
    path = FIXTURES_DIR / "scenarios.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_alternatives_fixture() -> dict[str, Any]:
    """Load candidate alternative connecting trains from timetable_alternatives.json."""
    path = FIXTURES_DIR / "timetable_alternatives.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_sample_updates() -> list[CanonicalUpdate]:
    """Load and normalize sample updates from sample_updates.json."""
    path = FIXTURES_DIR / "sample_updates.json"
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    return [normalize_update(item) for item in raw_items]


@lru_cache(maxsize=1)
def load_national_stations() -> list[dict[str, Any]]:
    """Load full India railway station coordinates from indian_stations.json."""
    path = FIXTURES_DIR / "indian_stations.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_national_trains() -> list[dict[str, Any]]:
    """Load full India timetable entries (5,197 trains) from indian_trains.json."""
    path = FIXTURES_DIR / "indian_trains.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _ist_hhmm_to_utc(journey_date: date, day_offset: int, hhmm: str) -> datetime:
    hour_str, minute_str = hhmm.split(":")
    local_dt = datetime(
        journey_date.year,
        journey_date.month,
        journey_date.day,
        int(hour_str),
        int(minute_str),
        tzinfo=IST_OFFSET,
    ) + timedelta(days=day_offset)
    return local_dt.astimezone(timezone.utc)


def get_route_for_journey(
    train_id: str,
    origin_station: str,
    destination_station: str,
    journey_date: date,
) -> dict[str, Any]:
    """Resolve ordered stops and sections with UTC scheduled timestamps for a journey."""
    clean_train = train_id.strip().upper()
    clean_origin = origin_station.strip().upper()
    clean_dest = destination_station.strip().upper()

    routes_data = load_routes_fixture()
    route = routes_data.get("routes", {}).get(clean_train)
    if route is None:
        from app.services.schedule_engine import resolve_national_train_route

        national_route = resolve_national_train_route(
            clean_train, clean_origin, clean_dest, journey_date
        )
        if national_route is not None:
            return national_route
        raise RouteNotFoundError(f"Train {clean_train!r} was not found in canonical route fixtures.")

    stops = route["stops"]
    origin_idx = next((i for i, s in enumerate(stops) if s["station_code"] == clean_origin), None)
    dest_idx = next((i for i, s in enumerate(stops) if s["station_code"] == clean_dest), None)

    if origin_idx is None or dest_idx is None:
        raise RouteNotFoundError(
            f"Segment {clean_origin} -> {clean_dest} not found on train {clean_train}."
        )
    if origin_idx >= dest_idx:
        raise RouteNotFoundError(
            f"Invalid station order for train {clean_train}: {clean_origin} does not precede {clean_dest}."
        )

    sliced_stops = stops[origin_idx : dest_idx + 1]
    base_day_offset = sliced_stops[0]["day_offset"]

    resolved_stops: list[dict[str, Any]] = []
    for pos, stop in enumerate(sliced_stops):
        rel_day = max(0, stop["day_offset"] - base_day_offset)
        arr_hhmm = stop.get("scheduled_arrival_hhmm")
        dep_hhmm = stop.get("scheduled_departure_hhmm")
        anchor_hhmm = arr_hhmm or dep_hhmm
        if not anchor_hhmm:
            raise RecordValidationError(
                f"Stop {stop['station_code']} on train {clean_train} has neither arrival nor departure time."
            )

        scheduled_arr_utc = _ist_hhmm_to_utc(journey_date, rel_day, anchor_hhmm)
        scheduled_dep_utc = (
            _ist_hhmm_to_utc(journey_date, rel_day, dep_hhmm)
            if dep_hhmm
            else scheduled_arr_utc
        )
        if scheduled_dep_utc < scheduled_arr_utc:
            scheduled_dep_utc = scheduled_dep_utc + timedelta(days=1)

        resolved_stops.append(
            {
                **stop,
                "dwell_minutes": 0 if (pos == 0 or pos == len(sliced_stops) - 1) else stop["dwell_minutes"],
                "section_runtime_minutes": 0 if pos == 0 else stop["section_runtime_minutes"],
                "scheduled_arrival": scheduled_arr_utc,
                "scheduled_departure": scheduled_dep_utc,
            }
        )

    resolved_sections = route["sections"][origin_idx:dest_idx]

    return {
        "train_id": route["train_id"],
        "train_name": route["train_name"],
        "train_type": route["train_type"],
        "origin_station": clean_origin,
        "destination_station": clean_dest,
        "journey_date": journey_date,
        "source_name": routes_data["source_name"],
        "stops": resolved_stops,
        "sections": resolved_sections,
    }


def get_station_transfer_config(
    station_code: str,
    user_fallback_minutes: int = 25,
) -> TransferConfigResponse:
    """Return validated station transfer config or an honest USER_CONFIGURED fallback."""
    clean_code = station_code.strip().upper()
    if not clean_code:
        raise RecordValidationError("station_code must not be blank.")
    if user_fallback_minutes < 0 or user_fallback_minutes > 360:
        raise RecordValidationError("user_fallback_minutes must be between 0 and 360.")

    configs = load_routes_fixture().get("station_transfer_configs", {})
    station_cfg = configs.get(clean_code)
    if station_cfg is not None:
        return TransferConfigResponse.model_validate(station_cfg)

    return TransferConfigResponse(
        station_code=clean_code,
        minimum_transfer_minutes=user_fallback_minutes,
        transfer_source=TransferSource.USER_CONFIGURED,
        confidence="USER_FALLBACK",
        note=(
            f"Station-specific minimum transfer time for {clean_code} is unavailable; "
            "using conservative user-configured estimate."
        ),
    )


def get_train_updates(
    train_id: str,
    *,
    retrieved_at: datetime | None = None,
    freshness_threshold_minutes: int | None = None,
) -> TrainUpdatesResponse:
    """Return normalized updates and provenance metadata for a train."""
    clean_train = train_id.strip().upper()
    if not clean_train:
        raise RecordValidationError("train_id must not be blank.")

    ref_retrieved = (
        _ensure_utc(retrieved_at, "retrieved_at")
        if retrieved_at is not None
        else datetime.now(timezone.utc)
    )
    matching = [u for u in load_sample_updates() if u.train_id == clean_train]
    provenance = compute_source_provenance(
        matching,
        retrieved_at=ref_retrieved,
        freshness_threshold_minutes=freshness_threshold_minutes,
    )

    return TrainUpdatesResponse(
        train_id=clean_train,
        source_type=provenance.type,
        source_name=provenance.name,
        freshness_status=provenance.freshness,
        retrieved_at=provenance.retrieved_at,
        updates=matching,
    )
