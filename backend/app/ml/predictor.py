"""Section runtime predictor interface, deterministic baseline, and safe ML fallback.

Implements TRD Section 6.1, 6.2, and 6.3 (Owner: Shashank).
Must operate offline with zero third-party network calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

from app.schemas import PredictionMethod

BASELINE_MODEL_VERSION = "baseline-v1.0"
DEFAULT_SEED = 42


class PredictionError(ValueError):
    """Raised when section prediction inputs violate physical or schema invariants."""


@dataclass(frozen=True)
class SectionContext:
    """Inputs required to predict runtime quantiles for a single route section."""

    section_id: str
    from_station: str
    to_station: str
    scheduled_runtime_minutes: float
    min_runtime_minutes: float | None = None
    max_runtime_minutes: float | None = None
    historical_median_runtime_minutes: float | None = None
    train_type: str = "Exp"
    departure_hour: int = 12
    day_of_week: int = 0
    month: int = 12
    current_delay_minutes: float = 0.0
    prior_delay_trend_minutes: float = 0.0
    dwell_minutes: float = 0.0
    disruption_factor: float = 1.0
    is_disruption_prone: bool = False
    is_fog_corridor: bool = False
    is_stale: bool = False


@dataclass(frozen=True)
class SectionPrediction:
    """TRD Sec 6.1 section prediction output."""

    runtime_p10_minutes: float
    runtime_p50_minutes: float
    runtime_p90_minutes: float
    method: PredictionMethod
    model_version: str
    feature_summary: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _coerce_context(context: SectionContext | Mapping[str, Any]) -> SectionContext:
    if isinstance(context, SectionContext):
        return context
    if isinstance(context, Mapping):
        return SectionContext(**context)
    raise PredictionError("context must be a SectionContext or mapping.")


def _validate_context(ctx: SectionContext) -> tuple[float, float, float]:
    """Validate section inputs and return (base_median, min_runtime, max_runtime)."""
    if not ctx.section_id.strip() or not ctx.from_station.strip() or not ctx.to_station.strip():
        raise PredictionError("section_id, from_station, and to_station must be non-empty.")

    sched = float(ctx.scheduled_runtime_minutes)
    if not math.isfinite(sched) or sched <= 0.0:
        raise PredictionError("scheduled_runtime_minutes must be a finite positive number.")

    if not math.isfinite(ctx.disruption_factor) or ctx.disruption_factor < 0.5 or ctx.disruption_factor > 5.0:
        raise PredictionError("disruption_factor must be between 0.5 and 5.0.")

    if not math.isfinite(ctx.dwell_minutes) or ctx.dwell_minutes < 0.0:
        raise PredictionError("dwell_minutes must be non-negative.")

    if not math.isfinite(ctx.current_delay_minutes):
        raise PredictionError("current_delay_minutes must be finite.")

    min_rt = (
        float(ctx.min_runtime_minutes)
        if ctx.min_runtime_minutes is not None
        else max(1.0, round(0.85 * sched, 2))
    )
    max_rt = (
        float(ctx.max_runtime_minutes)
        if ctx.max_runtime_minutes is not None
        else max(sched, round(2.5 * sched, 2))
    )
    if not math.isfinite(min_rt) or not math.isfinite(max_rt) or min_rt <= 0.0 or max_rt < min_rt:
        raise PredictionError("Section runtime bounds must satisfy 0 < min_runtime <= max_runtime.")

    base_rt = sched
    if ctx.historical_median_runtime_minutes is not None:
        hist = float(ctx.historical_median_runtime_minutes)
        if not math.isfinite(hist) or hist <= 0.0:
            raise PredictionError("historical_median_runtime_minutes must be positive when provided.")
        base_rt = hist

    return base_rt, min_rt, max_rt


def _predict_baseline(
    ctx: SectionContext,
    base_rt: float,
    min_rt: float,
    max_rt: float,
    extra_warnings: list[str] | None = None,
) -> SectionPrediction:
    warnings: list[str] = list(extra_warnings or [])

    excess_disruption = ctx.disruption_factor - 1.0
    disrupted_section = ctx.is_disruption_prone or ctx.is_fog_corridor

    # Disruption slows down disruption-prone / fog corridors more strongly than normal sections.
    if excess_disruption >= 0.0:
        sensitivity = 0.075 if disrupted_section else 0.02
    else:
        sensitivity = 0.06 if disrupted_section else 0.03

    p50_raw = base_rt * (1.0 + sensitivity * excess_disruption)

    # Near-symmetric baseline spread so clear-corridor Monte Carlo P50 stays anchored near scheduled time;
    # upper tail widens cleanly with disruption, fog corridors, inherited delay, and stale observations.
    lower_spread_ratio = 0.038 if not disrupted_section else 0.032
    if excess_disruption > 0.0:
        lower_spread_ratio = max(0.015, lower_spread_ratio / (1.0 + 0.5 * excess_disruption))

    delay_pressure = min(0.03, max(0.0, ctx.current_delay_minutes) / 2500.0)
    upper_spread_ratio = (
        0.042
        + (0.018 if disrupted_section else 0.0)
        + 0.065 * max(0.0, excess_disruption)
        + delay_pressure
    )

    if ctx.is_stale:
        # TRD Sec 5.3: widen uncertainty when the latest observation is stale.
        upper_spread_ratio *= 1.40
        lower_spread_ratio *= 1.15
        warnings.append("STALE_WIDENED_UNCERTAINTY")

    p10 = _clamp(p50_raw * (1.0 - lower_spread_ratio), min_rt, max_rt)
    p50 = _clamp(p50_raw, min_rt, max_rt)
    p90 = _clamp(p50_raw * (1.0 + upper_spread_ratio), min_rt, max_rt)

    # Monotonic ordering guard
    p10, p50, p90 = sorted((round(p10, 3), round(p50, 3), round(p90, 3)))

    return SectionPrediction(
        runtime_p10_minutes=p10,
        runtime_p50_minutes=p50,
        runtime_p90_minutes=p90,
        method=PredictionMethod.BASELINE,
        model_version=BASELINE_MODEL_VERSION,
        feature_summary={
            "scheduled_runtime_minutes": ctx.scheduled_runtime_minutes,
            "base_runtime_minutes": round(base_rt, 3),
            "min_runtime_minutes": min_rt,
            "max_runtime_minutes": max_rt,
            "disruption_factor": ctx.disruption_factor,
            "is_disruption_prone": ctx.is_disruption_prone,
            "is_fog_corridor": ctx.is_fog_corridor,
            "is_stale": ctx.is_stale,
        },
        warnings=list(dict.fromkeys(warnings)),
    )


def _ml_feature_vector(ctx: SectionContext) -> dict[str, Any]:
    """Non-leaking section features aligned with TRD Sec 6.3."""
    return {
        "train_type": ctx.train_type,
        "section_id": ctx.section_id,
        "scheduled_runtime_minutes": float(ctx.scheduled_runtime_minutes),
        "departure_hour": int(ctx.departure_hour),
        "day_of_week": int(ctx.day_of_week),
        "month": int(ctx.month),
        "current_delay_minutes": float(ctx.current_delay_minutes),
        "prior_delay_trend_minutes": float(ctx.prior_delay_trend_minutes),
        "dwell_minutes": float(ctx.dwell_minutes),
        "disruption_factor": float(ctx.disruption_factor),
        "is_disruption_prone": int(ctx.is_disruption_prone),
        "is_fog_corridor": int(ctx.is_fog_corridor),
    }


def _try_load_ml_artifact(model_path: str | Path) -> dict[str, Any]:
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(f"ML model artifact not found at {path}")
    # Support JSON metadata wrapper pointing to pickled/LightGBM quantile models
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "models" not in data:
            raise ValueError("Invalid JSON model manifest.")
        return data
    import joblib  # type: ignore[import-untyped]

    loaded = joblib.load(path)
    if not isinstance(loaded, dict) or "models" not in loaded:
        raise ValueError("Loaded ML artifact must contain 'models' mapping.")
    return loaded


def _predict_ml_quantiles(
    ctx: SectionContext,
    artifact: Mapping[str, Any],
    min_rt: float,
    max_rt: float,
) -> SectionPrediction:
    features = _ml_feature_vector(ctx)
    feature_cols: list[str] = list(artifact.get("feature_columns") or features.keys())
    try:
        import pandas as pd  # type: ignore[import-untyped]

        frame: Any = pd.DataFrame([{col: features[col] for col in feature_cols}])
        for cat_col in artifact.get("categorical_columns", []):
            if cat_col in frame.columns:
                frame[cat_col] = frame[cat_col].astype("category")
    except ImportError:
        frame = [[features[col] for col in feature_cols]]

    models = artifact["models"]
    raw_p10 = float(models["q10"].predict(frame)[0])
    raw_p50 = float(models["q50"].predict(frame)[0])
    raw_p90 = float(models["q90"].predict(frame)[0])

    warnings: list[str] = []
    if artifact.get("experimental", True):
        warnings.append("EXPERIMENTAL_ML_MODEL")

    if not (raw_p10 <= raw_p50 <= raw_p90):
        warnings.append("QUANTILE_CROSSING_REPAIRED")
        raw_p10, raw_p50, raw_p90 = sorted((raw_p10, raw_p50, raw_p90))

    if ctx.is_stale:
        spread_up = max(1.0, raw_p90 - raw_p50) * 1.35
        raw_p90 = raw_p50 + spread_up
        warnings.append("STALE_WIDENED_UNCERTAINTY")

    p10 = _clamp(raw_p10, min_rt, max_rt)
    p50 = _clamp(raw_p50, min_rt, max_rt)
    p90 = _clamp(raw_p90, min_rt, max_rt)
    p10, p50, p90 = sorted((round(p10, 3), round(p50, 3), round(p90, 3)))

    return SectionPrediction(
        runtime_p10_minutes=p10,
        runtime_p50_minutes=p50,
        runtime_p90_minutes=p90,
        method=PredictionMethod.LIGHTGBM_QUANTILE,
        model_version=str(artifact.get("model_version", "lgbm-quantile-exp-v1.0")),
        feature_summary={
            **features,
            "min_runtime_minutes": min_rt,
            "max_runtime_minutes": max_rt,
            "is_stale": ctx.is_stale,
        },
        warnings=list(dict.fromkeys(warnings)),
    )


def predict_section(
    context: SectionContext | Mapping[str, Any],
    *,
    enable_ml: bool | None = None,
    model_path: str | Path | None = None,
) -> SectionPrediction:
    """Predict section runtime P10/P50/P90 with automatic fallback to BASELINE."""
    ctx = _coerce_context(context)
    base_rt, min_rt, max_rt = _validate_context(ctx)

    ml_requested = (
        enable_ml
        if enable_ml is not None
        else os.getenv("RAILETA_ENABLE_ML", "false").strip().lower() in {"1", "true", "yes"}
    )
    resolved_model_path = model_path or os.getenv("RAILETA_ML_MODEL_PATH", "").strip()

    if ml_requested and resolved_model_path:
        try:
            artifact = _try_load_ml_artifact(resolved_model_path)
            return _predict_ml_quantiles(ctx, artifact, min_rt, max_rt)
        except Exception:
            return _predict_baseline(
                ctx,
                base_rt,
                min_rt,
                max_rt,
                extra_warnings=["ML_FALLBACK_TO_BASELINE"],
            )

    if ml_requested and not resolved_model_path:
        return _predict_baseline(
            ctx,
            base_rt,
            min_rt,
            max_rt,
            extra_warnings=["ML_FALLBACK_TO_BASELINE"],
        )

    return _predict_baseline(ctx, base_rt, min_rt, max_rt)
