"""Alternative connecting train filter and ranker (Owner: Trishank, Phase 2E / T2.1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping

from app.schemas import (
    AlternativeService,
    ArrivalQuantiles,
    RiskBand,
    TransferSource,
)
from app.services.connection_risk import (
    DEFAULT_MINIMUM_TRANSFER_MINUTES,
    evaluate_connection_risk,
)
from app.services.data_provider import IST_OFFSET, load_alternatives_fixture


class AlternativesError(ValueError):
    """Raised when inputs to alternative service selection are invalid."""


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise AlternativesError(f"{field_name} must be timezone-aware (ISO-8601 with offset).")
    return dt.astimezone(timezone.utc)


def _resolve_departure_utc(
    item: Mapping[str, Any],
    arrival_p50_utc: datetime,
    anchor_date: date | None,
) -> datetime:
    if item.get("departure_at"):
        raw = item["departure_at"]
        dep_dt = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
        return _ensure_utc(dep_dt, "departure_at")

    hhmm = item.get("departure_hhmm")
    if not hhmm or ":" not in hhmm:
        raise AlternativesError(
            f"Alternative record {item.get('train_id')!r} lacks departure_at and departure_hhmm."
        )

    hour_str, minute_str = hhmm.split(":")
    arrival_p50_ist = arrival_p50_utc.astimezone(IST_OFFSET)
    ref_date = anchor_date or arrival_p50_ist.date()

    dep_ist = datetime(
        ref_date.year,
        ref_date.month,
        ref_date.day,
        int(hour_str),
        int(minute_str),
        tzinfo=IST_OFFSET,
    )
    dep_utc = dep_ist.astimezone(timezone.utc)

    # Handle midnight-crossing arrivals (e.g. incoming arrives 23:45 IST, alternative departs 00:30 IST)
    if anchor_date is None and dep_utc < arrival_p50_utc - timedelta(hours=12):
        dep_utc = (dep_ist + timedelta(days=1)).astimezone(timezone.utc)

    return dep_utc


def _resolve_retrieved_at_utc(item: Mapping[str, Any], fallback_now: datetime) -> datetime:
    raw = item.get("retrieved_at")
    if not raw:
        return fallback_now
    dt = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
    return _ensure_utc(dt, "retrieved_at")


def _national_schedule_candidates(clean_station: str) -> list[dict[str, Any]]:
    """Build catchable onward candidates from the 5,197-train India index when no static fixture exists."""
    from app.services.schedule_engine import get_schedule_index

    idx = get_schedule_index()
    hub_groups: tuple[tuple[str, ...], ...] = (
        ("HYB", "SC", "KCG", "LPI"),
        ("VSG", "MAO", "KRMI", "THVM"),
        ("NDLS", "DLI", "NZM", "ANVT", "DEE"),
        ("CSMT", "LTT", "DR", "BCT", "MMCT", "BDTS", "PNVL"),
        ("MAS", "MS", "TBM"),
        ("HWH", "SDAH", "KOAA", "SHM"),
        ("SBC", "YPR", "SMVB", "KJM", "BNC"),
    )
    station_codes = {clean_station}
    for group in hub_groups:
        if clean_station in group:
            station_codes = set(group)
            break

    generated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for train in idx.trains:
        for st in train.stops[:-1]:
            if st.station_code not in station_codes:
                continue
            if train.train_id in seen_ids:
                break
            seen_ids.add(train.train_id)
            dep_hhmm = st.dep_hhmm or st.arr_hhmm or "08:00"
            rem_duration = max(45, train.stops[-1].arr_min - st.dep_min)
            generated.append(
                {
                    "train_id": train.train_id,
                    "train_name": train.train_name,
                    "departure_hhmm": dep_hhmm,
                    "duration_minutes": min(rem_duration, 1800),
                    "source_name": "Indian Railways 5,197-Train Schedule",
                }
            )
            break
        if len(generated) >= 30:
            break
    return generated


def get_alternatives(
    arrival: ArrivalQuantiles,
    destination_station: str,
    minimum_transfer_minutes: int | None = None,
    *,
    now: datetime | None = None,
    anchor_date: date | None = None,
    exclude_train_id: str | None = None,
    limit: int = 5,
    alternatives_override: list[Mapping[str, Any]] | None = None,
) -> list[AlternativeService]:
    """Filter candidate connections for feasibility (D_alt >= P50 + M) and rank them.

    Ranking order:
      1. SAFE candidates (P90 + M <= D_alt) before AT_RISK candidates (P50 + M <= D_alt < P90 + M)
      2. Earliest expected arrival at the alternative train's destination (dep + duration_minutes)
      3. Larger P90 transfer buffer, then train_id for deterministic tie-breaking
    """
    if not isinstance(arrival, ArrivalQuantiles):
        arrival = ArrivalQuantiles.model_validate(arrival)

    clean_station = destination_station.strip().upper()
    if not clean_station:
        raise AlternativesError("destination_station must not be blank.")
    if limit <= 0:
        raise AlternativesError("limit must be positive.")

    now_utc = _ensure_utc(now, "now") if now is not None else datetime.now(timezone.utc)
    effective_m = (
        DEFAULT_MINIMUM_TRANSFER_MINUTES
        if minimum_transfer_minutes is None
        else minimum_transfer_minutes
    )
    if effective_m < 0 or effective_m > 360:
        raise AlternativesError("minimum_transfer_minutes must be between 0 and 360.")

    if alternatives_override is not None:
        raw_candidates = list(alternatives_override)
    else:
        fixture = load_alternatives_fixture()
        by_station = fixture.get("alternatives_by_station", {})
        if clean_station in by_station:
            raw_candidates = list(by_station[clean_station])
        else:
            raw_candidates = _national_schedule_candidates(clean_station)

    excluded = exclude_train_id.strip().upper() if exclude_train_id else None
    arrival_p50_utc = arrival.p50.astimezone(timezone.utc)

    ranked_rows: list[tuple[int, datetime, int, str, AlternativeService]] = []

    for item in raw_candidates:
        train_id = str(item.get("train_id", "")).strip().upper()
        if not train_id or (excluded and train_id == excluded):
            continue

        dep_utc = _resolve_departure_utc(item, arrival_p50_utc, anchor_date)
        assessment = evaluate_connection_risk(
            arrival=arrival,
            departure_at=dep_utc,
            minimum_transfer_minutes=effective_m,
            transfer_source=TransferSource.USER_CONFIGURED,
            now=now_utc,
        )

        # Only surface feasible later trains (SAFE or AT_RISK); skip DEPARTED and HIGH_RISK.
        if assessment.risk_band not in (RiskBand.SAFE, RiskBand.AT_RISK):
            continue

        duration_min = item.get("duration_minutes")
        expected_arrival_utc = (
            dep_utc + timedelta(minutes=int(duration_min))
            if duration_min is not None
            else dep_utc
        )
        retrieved_utc = _resolve_retrieved_at_utc(item, now_utc)
        source_name = str(item.get("source_name") or "RailETA Timetable Fixture").strip()
        train_name = str(item.get("train_name") or f"Train {train_id}").strip()

        service = AlternativeService(
            train_id=train_id,
            train_name=train_name,
            departure_at=dep_utc,
            buffer_after_p90_minutes=assessment.buffer_p90_minutes,
            source_name=source_name,
            retrieved_at=retrieved_utc,
        )

        risk_priority = 0 if assessment.risk_band == RiskBand.SAFE else 1
        ranked_rows.append(
            (
                risk_priority,
                expected_arrival_utc,
                -assessment.buffer_p90_minutes,
                train_id,
                service,
            )
        )

    ranked_rows.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    return [row[4] for row in ranked_rows[:limit]]
