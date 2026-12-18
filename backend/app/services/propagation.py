"""Route-level delay propagation and Monte Carlo arrival quantile aggregation.

Implements TRD Section 6.4 and 6.5 (Owner: Shashank).
Pure Python standard-library implementation so AWS Lambda inference stays lightweight.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import random
from typing import Any, Mapping, Sequence

from app.ml.predictor import (
    BASELINE_MODEL_VERSION,
    DEFAULT_SEED,
    SectionContext,
    SectionPrediction,
    predict_section,
)
from app.schemas import (
    ArrivalQuantiles,
    CanonicalUpdate,
    PredictionMethod,
    StationPropagation,
)
from app.services.data_provider import IST_OFFSET

DEFAULT_MONTE_CARLO_SAMPLES = 1000


class PropagationError(ValueError):
    """Raised when route or update inputs for delay propagation are invalid."""


@dataclass(frozen=True)
class PropagationResult:
    """Complete route propagation output ready for API response assembly."""

    arrival: ArrivalQuantiles
    sections: list[StationPropagation]
    method: PredictionMethod
    model_version: str
    warnings: list[str]
    anchor_station: str
    anchor_delay_minutes: int
    disruption_factor: float
    num_samples: int
    disrupted_section_count: int
    total_intermediate_dwell_minutes: int
    section_predictions: list[SectionPrediction] = field(default_factory=list)


def _quantile_linear(sorted_values: Sequence[float], q: float) -> float:
    """Compute linear-interpolated empirical quantile for q in [0, 1]."""
    n = len(sorted_values)
    if n == 0:
        raise PropagationError("Cannot compute quantile of empty sample list.")
    if n == 1:
        return float(sorted_values[0])
    pos = q * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo]))


def _sample_section_runtime(
    rng: random.Random,
    p10: float,
    p50: float,
    p90: float,
    min_rt: float,
    max_rt: float,
) -> float:
    """Sample one section runtime from a piecewise-linear quantile distribution."""
    u = rng.random()
    if u < 0.10:
        # Lower tail between min_rt and p10
        lower_extrap = p10 - ((0.10 - u) / 0.40) * max(0.0, p50 - p10)
        return max(min_rt, min(p10, lower_extrap))
    if u <= 0.50:
        return p10 + ((u - 0.10) / 0.40) * (p50 - p10)
    if u <= 0.90:
        return p50 + ((u - 0.50) / 0.40) * (p90 - p50)
    # Upper tail between p90 and max_rt
    upper_extrap = p90 + ((u - 0.90) / 0.40) * max(0.0, p90 - p50)
    return min(max_rt, max(p90, upper_extrap))


def _resolve_anchor(
    stops: Sequence[Mapping[str, Any]],
    latest_update: CanonicalUpdate | None,
    initial_delay_minutes: int,
) -> tuple[int, datetime, int]:
    """Resolve (anchor_stop_index, anchor_arrival_utc, anchor_delay_minutes)."""
    if latest_update is None:
        anchor_sched = stops[0]["scheduled_arrival"]
        return 0, anchor_sched + timedelta(minutes=initial_delay_minutes), initial_delay_minutes

    update_station = latest_update.station_code.strip().upper()
    matched_idx = next(
        (i for i, stop in enumerate(stops) if stop["station_code"].upper() == update_station),
        None,
    )

    if matched_idx is None:
        # Update is from an upstream station prior to origin or synthetic "SIM" marker.
        anchor_sched = stops[0]["scheduled_arrival"]
        delay_min = int(latest_update.delay_minutes)
        return 0, anchor_sched + timedelta(minutes=delay_min), delay_min

    anchor_stop = stops[matched_idx]
    anchor_sched = anchor_stop["scheduled_arrival"]
    delay_min = int(latest_update.delay_minutes)

    if latest_update.actual_or_reported_arrival is not None:
        reported = latest_update.actual_or_reported_arrival.astimezone(timezone.utc)
        # Use reported arrival directly when it belongs to the same journey window.
        if abs((reported - anchor_sched).total_seconds()) <= 43200:
            return matched_idx, reported, round((reported - anchor_sched).total_seconds() / 60.0)

    return matched_idx, anchor_sched + timedelta(minutes=delay_min), delay_min


def _round_dt_minutes(dt: datetime) -> datetime:
    """Round UTC datetime to nearest whole minute for clean timetable outputs."""
    epoch_seconds = dt.timestamp()
    rounded_seconds = round(epoch_seconds / 60.0) * 60.0
    return datetime.fromtimestamp(rounded_seconds, tz=timezone.utc)


def propagate_route(
    route: Mapping[str, Any],
    *,
    latest_update: CanonicalUpdate | None = None,
    initial_delay_minutes: int = 0,
    disruption_factor: float = 1.0,
    is_stale: bool = False,
    num_samples: int = DEFAULT_MONTE_CARLO_SAMPLES,
    seed: int = DEFAULT_SEED,
    enable_ml: bool | None = None,
    model_path: str | None = None,
) -> PropagationResult:
    """Propagate delay across remaining route sections using route-level Monte Carlo sampling.

    Invariants:
      - Route P10/P50/P90 are computed from end-to-end sampled trajectories, never by
        summing per-section quantiles.
      - Monotonic quantile ordering (p10 <= p50 <= p90) is enforced on every stop and
        the final ArrivalQuantiles.
      - When latest_update matches an intermediate stop, propagation re-anchors there.
    """
    stops: Sequence[Mapping[str, Any]] = route.get("stops") or []
    sections: Sequence[Mapping[str, Any]] = route.get("sections") or []
    if len(stops) < 2:
        raise PropagationError("Route must contain at least an origin and destination stop.")
    if len(sections) != len(stops) - 1:
        raise PropagationError("Route sections count must equal len(stops) - 1.")
    if num_samples < 50:
        raise PropagationError("num_samples must be at least 50 for stable quantile estimation.")
    if disruption_factor < 0.5 or disruption_factor > 5.0:
        raise PropagationError("disruption_factor must be between 0.5 and 5.0.")

    anchor_idx, anchor_arrival_utc, anchor_delay_min = _resolve_anchor(
        stops, latest_update, initial_delay_minutes
    )
    train_type = str(route.get("train_type", "Exp"))

    station_outputs: list[StationPropagation] = []
    warnings: list[str] = []
    section_predictions: list[SectionPrediction] = []
    methods_used: set[PredictionMethod] = set()
    model_versions: set[str] = set()

    # 1. Record stops up to and including the observed/anchored stop.
    for idx in range(anchor_idx + 1):
        stop = stops[idx]
        sched_arr: datetime = stop["scheduled_arrival"].astimezone(timezone.utc)
        if idx == anchor_idx:
            obs_arr = _round_dt_minutes(anchor_arrival_utc)
            delay_val = anchor_delay_min
        else:
            # Passed stations prior to the observation anchor carry the observed offset.
            obs_arr = _round_dt_minutes(sched_arr + timedelta(minutes=anchor_delay_min))
            delay_val = anchor_delay_min

        station_outputs.append(
            StationPropagation(
                station_code=stop["station_code"],
                station_name=stop["station_name"],
                scheduled_arrival=sched_arr,
                predicted_p10=obs_arr,
                predicted_p50=obs_arr,
                predicted_p90=obs_arr,
                dwell_minutes=int(stop["dwell_minutes"]),
                delay_minutes_p50=int(delay_val),
                is_disrupted=bool(stop.get("is_fog_corridor", False) and disruption_factor > 1.0),
                lat=stop.get("lat"),
                lng=stop.get("lng"),
                is_major_stop=stop.get("is_major_stop"),
            )
        )

    # 2. Predict each remaining section once, then run N Monte Carlo trajectories end-to-end.
    anchor_epoch = anchor_arrival_utc.timestamp()
    sample_epochs: list[float] = [anchor_epoch] * num_samples
    rng = random.Random(seed)
    disrupted_section_count = 0
    total_intermediate_dwell = 0

    for sec_idx in range(anchor_idx, len(sections)):
        from_stop = stops[sec_idx]
        to_stop = stops[sec_idx + 1]
        sec = sections[sec_idx]

        dwell_min = int(from_stop["dwell_minutes"])
        if sec_idx > anchor_idx or anchor_idx > 0:
            total_intermediate_dwell += dwell_min

        is_disrupted = bool(
            sec.get("is_disruption_prone", False)
            or from_stop.get("is_fog_corridor", False)
            or to_stop.get("is_fog_corridor", False)
        )
        if is_disrupted and disruption_factor > 1.0:
            disrupted_section_count += 1

        # Current median delay entering this section
        median_entering_epoch = _quantile_linear(sorted(sample_epochs), 0.50)
        entering_delay_min = (
            median_entering_epoch - from_stop["scheduled_arrival"].timestamp()
        ) / 60.0
        from_dep_ist = datetime.fromtimestamp(median_entering_epoch, tz=timezone.utc).astimezone(
            IST_OFFSET
        )

        sec_pred = predict_section(
            SectionContext(
                section_id=str(sec["section_id"]),
                from_station=str(sec["from_station"]),
                to_station=str(sec["to_station"]),
                scheduled_runtime_minutes=float(sec["scheduled_runtime_minutes"]),
                min_runtime_minutes=float(sec["min_runtime_minutes"]),
                max_runtime_minutes=float(sec["max_runtime_minutes"]),
                train_type=train_type,
                departure_hour=from_dep_ist.hour,
                day_of_week=from_dep_ist.weekday(),
                month=from_dep_ist.month,
                current_delay_minutes=entering_delay_min,
                prior_delay_trend_minutes=entering_delay_min - float(anchor_delay_min),
                dwell_minutes=float(dwell_min),
                disruption_factor=float(disruption_factor),
                is_disruption_prone=bool(sec.get("is_disruption_prone", False)),
                is_fog_corridor=bool(
                    from_stop.get("is_fog_corridor", False) or to_stop.get("is_fog_corridor", False)
                ),
                is_stale=is_stale,
            ),
            enable_ml=enable_ml,
            model_path=model_path,
        )
        section_predictions.append(sec_pred)
        methods_used.add(sec_pred.method)
        model_versions.add(sec_pred.model_version)
        warnings.extend(sec_pred.warnings)

        min_rt = float(sec["min_runtime_minutes"])
        max_rt = float(sec["max_runtime_minutes"])
        dwell_seconds = dwell_min * 60.0

        # TRD Sec 6.4 equations for each Monte Carlo sample:
        #   departure_i = arrival_i + predicted_dwell_i
        #   arrival_(i+1) = departure_i + predicted_runtime_i
        for s_idx in range(num_samples):
            sampled_rt = _sample_section_runtime(
                rng,
                sec_pred.runtime_p10_minutes,
                sec_pred.runtime_p50_minutes,
                sec_pred.runtime_p90_minutes,
                min_rt,
                max_rt,
            )
            sample_epochs[s_idx] = sample_epochs[s_idx] + dwell_seconds + sampled_rt * 60.0

        sorted_epochs = sorted(sample_epochs)
        raw_p10 = datetime.fromtimestamp(_quantile_linear(sorted_epochs, 0.10), tz=timezone.utc)
        raw_p50 = datetime.fromtimestamp(_quantile_linear(sorted_epochs, 0.50), tz=timezone.utc)
        raw_p90 = datetime.fromtimestamp(_quantile_linear(sorted_epochs, 0.90), tz=timezone.utc)

        p10_dt, p50_dt, p90_dt = sorted(
            (_round_dt_minutes(raw_p10), _round_dt_minutes(raw_p50), _round_dt_minutes(raw_p90))
        )

        to_sched: datetime = to_stop["scheduled_arrival"].astimezone(timezone.utc)
        delay_p50_min = round((p50_dt - to_sched).total_seconds() / 60.0)

        station_outputs.append(
            StationPropagation(
                station_code=to_stop["station_code"],
                station_name=to_stop["station_name"],
                scheduled_arrival=to_sched,
                predicted_p10=p10_dt,
                predicted_p50=p50_dt,
                predicted_p90=p90_dt,
                dwell_minutes=int(to_stop["dwell_minutes"]),
                delay_minutes_p50=int(delay_p50_min),
                is_disrupted=bool(is_disrupted and disruption_factor > 1.0),
                lat=to_stop.get("lat"),
                lng=to_stop.get("lng"),
                is_major_stop=to_stop.get("is_major_stop"),
            )
        )

    final_stop = station_outputs[-1]
    arrival_quantiles = ArrivalQuantiles(
        scheduled_at=final_stop.scheduled_arrival,
        p10=final_stop.predicted_p10,
        p50=final_stop.predicted_p50,
        p90=final_stop.predicted_p90,
    )

    if anchor_idx < len(sections):
        # TRD Sec 6.5: explicitly note independence assumption for route-level Monte Carlo sampling.
        warnings.append("SECTION_SAMPLES_INDEPENDENT")

    if PredictionMethod.LIGHTGBM_QUANTILE in methods_used and len(methods_used) == 1:
        overall_method = PredictionMethod.LIGHTGBM_QUANTILE
        overall_version = next(iter(model_versions))
    else:
        overall_method = PredictionMethod.BASELINE
        overall_version = BASELINE_MODEL_VERSION

    return PropagationResult(
        arrival=arrival_quantiles,
        sections=station_outputs,
        method=overall_method,
        model_version=overall_version,
        warnings=list(dict.fromkeys(warnings)),
        anchor_station=stops[anchor_idx]["station_code"],
        anchor_delay_minutes=int(anchor_delay_min),
        disruption_factor=float(disruption_factor),
        num_samples=num_samples,
        disrupted_section_count=disrupted_section_count,
        total_intermediate_dwell_minutes=total_intermediate_dwell,
        section_predictions=section_predictions,
    )
