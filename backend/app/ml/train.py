"""LightGBM quantile training, grouped evaluation, and baseline comparison pipeline.

Implements Day 2 Block 2D / TRD Sec 6.3 / PRD Sec 10 (Owner: Shashank).

Important validity rules:
  - Never train or evaluate on duplicated/synthetic rows as independent real journeys.
  - Always split by journey_group or chronological date to prevent data leakage.
  - If historical data is insufficient or LightGBM is unavailable, keep BASELINE active
    and mark ML experimental.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.ml.predictor import SectionContext, predict_section
from app.services.data_provider import load_routes_fixture, load_sample_updates

MIN_DISTINCT_JOURNEY_GROUPS = 50
FEATURE_COLUMNS = [
    "train_type",
    "section_id",
    "scheduled_runtime_minutes",
    "departure_hour",
    "day_of_week",
    "month",
    "current_delay_minutes",
    "prior_delay_trend_minutes",
    "dwell_minutes",
    "disruption_factor",
    "is_disruption_prone",
    "is_fog_corridor",
]
CATEGORICAL_COLUMNS = ["train_type", "section_id"]
TARGET_COLUMN = "actual_runtime_minutes"


class TrainingPipelineError(ValueError):
    """Raised when training data violates schema or validity checks."""


@dataclass(frozen=True)
class DatasetAudit:
    """Honest quality audit of an empirical training dataset."""

    total_rows: int
    distinct_journey_groups: int
    distinct_dates: int
    duplicate_row_count: int
    sufficient_for_ml: bool
    reason: str


@dataclass(frozen=True)
class EvaluationMetrics:
    """Held-out quantile and median accuracy metrics per TRD Sec 6.3."""

    sample_count: int
    mae_p50_minutes: float
    pinball_q10: float
    pinball_q50: float
    pinball_q90: float
    interval_coverage_p10_p90: float


def pinball_loss(y_true: Sequence[float], y_pred: Sequence[float], quantile: float) -> float:
    """Compute mean pinball (quantile) loss for a target quantile in (0, 1)."""
    if len(y_true) == 0 or len(y_true) != len(y_pred):
        raise TrainingPipelineError("y_true and y_pred must be non-empty and equal length.")
    if not (0.0 < quantile < 1.0):
        raise TrainingPipelineError("quantile must be strictly between 0 and 1.")

    total = 0.0
    for actual, pred in zip(y_true, y_pred):
        diff = float(actual) - float(pred)
        total += max(quantile * diff, (quantile - 1.0) * diff)
    return round(total / len(y_true), 4)


def mean_absolute_error(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    """Compute MAE for median (P50) runtime forecasts."""
    if len(y_true) == 0 or len(y_true) != len(y_pred):
        raise TrainingPipelineError("y_true and y_pred must be non-empty and equal length.")
    total = sum(abs(float(a) - float(p)) for a, p in zip(y_true, y_pred))
    return round(total / len(y_true), 4)


def interval_coverage(
    y_true: Sequence[float], y_p10: Sequence[float], y_p90: Sequence[float]
) -> float:
    """Compute empirical fraction of actuals inside [P10, P90]."""
    if len(y_true) == 0 or not (len(y_true) == len(y_p10) == len(y_p90)):
        raise TrainingPipelineError("All quantile arrays must be non-empty and equal length.")
    covered = sum(
        1 for a, lo, hi in zip(y_true, y_p10, y_p90) if float(lo) <= float(a) <= float(hi)
    )
    return round(covered / len(y_true), 4)


def audit_training_dataset(rows: Sequence[Mapping[str, Any]]) -> DatasetAudit:
    """Audit dataset size, journey-group diversity, and duplicate records before ML training."""
    total_rows = len(rows)
    if total_rows == 0:
        return DatasetAudit(
            total_rows=0,
            distinct_journey_groups=0,
            distinct_dates=0,
            duplicate_row_count=0,
            sufficient_for_ml=False,
            reason="Dataset is empty; keep BASELINE predictor active.",
        )

    journey_groups = {
        str(r.get("journey_group") or f"{r.get('train_id', '')}_{r.get('journey_date', '')}")
        for r in rows
    }
    dates = {str(r.get("journey_date", "")) for r in rows if r.get("journey_date")}

    dedup_keys = {
        (
            str(r.get("train_id", "")),
            str(r.get("journey_date", "")),
            str(r.get("section_id", "")),
            str(r.get(TARGET_COLUMN, "")),
        )
        for r in rows
    }
    duplicate_count = total_rows - len(dedup_keys)

    if duplicate_count > 0:
        return DatasetAudit(
            total_rows=total_rows,
            distinct_journey_groups=len(journey_groups),
            distinct_dates=len(dates),
            duplicate_row_count=duplicate_count,
            sufficient_for_ml=False,
            reason=(
                f"Detected {duplicate_count} duplicate section/journey rows; "
                "refusing to train ML on duplicated records per PRD Sec 10."
            ),
        )

    if len(journey_groups) < MIN_DISTINCT_JOURNEY_GROUPS:
        return DatasetAudit(
            total_rows=total_rows,
            distinct_journey_groups=len(journey_groups),
            distinct_dates=len(dates),
            duplicate_row_count=0,
            sufficient_for_ml=False,
            reason=(
                f"Only {len(journey_groups)} distinct journey groups available "
                f"(minimum {MIN_DISTINCT_JOURNEY_GROUPS} required); keep BASELINE active."
            ),
        )

    return DatasetAudit(
        total_rows=total_rows,
        distinct_journey_groups=len(journey_groups),
        distinct_dates=len(dates),
        duplicate_row_count=0,
        sufficient_for_ml=True,
        reason="Dataset passed uniqueness and journey-group volume checks.",
    )


def grouped_chronological_split(
    rows: Sequence[Mapping[str, Any]],
    *,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Split rows by chronological journey group so no journey spans train/val/test."""
    if not rows:
        raise TrainingPipelineError("Cannot split an empty dataset.")
    if train_frac <= 0 or val_frac <= 0 or (train_frac + val_frac) >= 1.0:
        raise TrainingPipelineError("train_frac and val_frac must be positive and sum to < 1.0.")

    groups_order: dict[str, str] = {}
    grouped_rows: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        group_key = str(
            row.get("journey_group") or f"{row.get('train_id', 'UNK')}_{row.get('journey_date', '')}"
        )
        date_key = str(row.get("journey_date") or "")
        if group_key not in groups_order or date_key < groups_order[group_key]:
            groups_order[group_key] = date_key
        grouped_rows.setdefault(group_key, []).append(dict(row))

    ordered_groups = sorted(grouped_rows.keys(), key=lambda g: (groups_order[g], g))
    if len(ordered_groups) < 3:
        raise TrainingPipelineError("At least 3 distinct journey groups are required to split.")

    n_groups = len(ordered_groups)
    train_end = max(1, int(round(n_groups * train_frac)))
    val_end = max(train_end + 1, min(n_groups - 1, int(round(n_groups * (train_frac + val_frac)))))

    train_rows = [r for g in ordered_groups[:train_end] for r in grouped_rows[g]]
    val_rows = [r for g in ordered_groups[train_end:val_end] for r in grouped_rows[g]]
    test_rows = [r for g in ordered_groups[val_end:] for r in grouped_rows[g]]
    return train_rows, val_rows, test_rows


def evaluate_baseline_predictions(rows: Sequence[Mapping[str, Any]]) -> EvaluationMetrics:
    """Evaluate the deterministic baseline predictor on a labelled section dataset."""
    y_true: list[float] = []
    p10_preds: list[float] = []
    p50_preds: list[float] = []
    p90_preds: list[float] = []

    for row in rows:
        ctx = SectionContext(
            section_id=str(row["section_id"]),
            from_station=str(row.get("from_station", "ORIG")),
            to_station=str(row.get("to_station", "DEST")),
            scheduled_runtime_minutes=float(row["scheduled_runtime_minutes"]),
            min_runtime_minutes=row.get("min_runtime_minutes"),
            max_runtime_minutes=row.get("max_runtime_minutes"),
            train_type=str(row.get("train_type", "Exp")),
            departure_hour=int(row.get("departure_hour", 12)),
            day_of_week=int(row.get("day_of_week", 0)),
            month=int(row.get("month", 12)),
            current_delay_minutes=float(row.get("current_delay_minutes", 0.0)),
            prior_delay_trend_minutes=float(row.get("prior_delay_trend_minutes", 0.0)),
            dwell_minutes=float(row.get("dwell_minutes", 0.0)),
            disruption_factor=float(row.get("disruption_factor", 1.0)),
            is_disruption_prone=bool(row.get("is_disruption_prone", False)),
            is_fog_corridor=bool(row.get("is_fog_corridor", False)),
        )
        pred = predict_section(ctx, enable_ml=False)
        y_true.append(float(row[TARGET_COLUMN]))
        p10_preds.append(pred.runtime_p10_minutes)
        p50_preds.append(pred.runtime_p50_minutes)
        p90_preds.append(pred.runtime_p90_minutes)

    return EvaluationMetrics(
        sample_count=len(y_true),
        mae_p50_minutes=mean_absolute_error(y_true, p50_preds),
        pinball_q10=pinball_loss(y_true, p10_preds, 0.10),
        pinball_q50=pinball_loss(y_true, p50_preds, 0.50),
        pinball_q90=pinball_loss(y_true, p90_preds, 0.90),
        interval_coverage_p10_p90=interval_coverage(y_true, p10_preds, p90_preds),
    )


def train_lightgbm_quantiles(
    rows: Sequence[Mapping[str, Any]],
    *,
    output_path: str | Path | None = None,
    force_experimental: bool = False,
) -> dict[str, Any]:
    """Train q=0.10, 0.50, 0.90 LightGBM quantile models if dataset and deps allow.

    Returns a structured report comparing LightGBM against the deterministic baseline.
    If dataset audit fails (unless force_experimental=True for unit tests) or lightgbm
    is not installed, returns an honest status report without failing the application.
    """
    audit = audit_training_dataset(rows)
    if not audit.sufficient_for_ml and not force_experimental:
        return {
            "trained": False,
            "active_predictor": "BASELINE",
            "ml_status": "EXPERIMENTAL_NOT_TRAINED",
            "audit": audit,
            "baseline_metrics": None,
            "lightgbm_metrics": None,
        }

    try:
        import joblib  # type: ignore[import-untyped]
        import lightgbm as lgb  # type: ignore[import-untyped]
        import pandas as pd  # type: ignore[import-untyped]
    except ImportError as exc:
        return {
            "trained": False,
            "active_predictor": "BASELINE",
            "ml_status": f"LIGHTGBM_DEPENDENCY_MISSING: {exc}",
            "audit": audit,
            "baseline_metrics": None,
            "lightgbm_metrics": None,
        }

    train_rows, val_rows, test_rows = grouped_chronological_split(rows)

    def _to_xy(subset: Sequence[Mapping[str, Any]]):
        frame = pd.DataFrame([{col: r[col] for col in FEATURE_COLUMNS} for r in subset])
        for cat_col in CATEGORICAL_COLUMNS:
            frame[cat_col] = frame[cat_col].astype("category")
        target = pd.Series([float(r[TARGET_COLUMN]) for r in subset])
        return frame, target

    X_train, y_train = _to_xy(train_rows)
    X_val, y_val = _to_xy(val_rows)
    X_test, y_test = _to_xy(test_rows)

    models: dict[str, Any] = {}
    for label, alpha in (("q10", 0.10), ("q50", 0.50), ("q90", 0.90)):
        reg = lgb.LGBMRegressor(
            objective="quantile",
            alpha=alpha,
            n_estimators=120,
            learning_rate=0.05,
            num_leaves=15,
            min_child_samples=5,
            random_state=42,
            verbose=-1,
        )
        reg.fit(
            X_train,
            y_train,
            eval_set=[(X_val, y_val)],
        )
        models[label] = reg

    raw_p10 = models["q10"].predict(X_test)
    raw_p50 = models["q50"].predict(X_test)
    raw_p90 = models["q90"].predict(X_test)

    repaired = [sorted((float(a), float(b), float(c))) for a, b, c in zip(raw_p10, raw_p50, raw_p90)]
    p10_test = [r[0] for r in repaired]
    p50_test = [r[1] for r in repaired]
    p90_test = [r[2] for r in repaired]
    y_test_list = [float(v) for v in y_test]

    lgb_metrics = EvaluationMetrics(
        sample_count=len(y_test_list),
        mae_p50_minutes=mean_absolute_error(y_test_list, p50_test),
        pinball_q10=pinball_loss(y_test_list, p10_test, 0.10),
        pinball_q50=pinball_loss(y_test_list, p50_test, 0.50),
        pinball_q90=pinball_loss(y_test_list, p90_test, 0.90),
        interval_coverage_p10_p90=interval_coverage(y_test_list, p10_test, p90_test),
    )
    baseline_metrics = evaluate_baseline_predictions(test_rows)

    artifact = {
        "model_version": "lgbm-quantile-exp-v1.0",
        "experimental": True,
        "feature_columns": FEATURE_COLUMNS,
        "categorical_columns": CATEGORICAL_COLUMNS,
        "models": models,
        "baseline_metrics": baseline_metrics.__dict__,
        "lightgbm_metrics": lgb_metrics.__dict__,
    }

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(artifact, out)

    outperforms = lgb_metrics.mae_p50_minutes <= baseline_metrics.mae_p50_minutes
    return {
        "trained": True,
        "active_predictor": "LIGHTGBM_QUANTILE" if (audit.sufficient_for_ml and outperforms) else "BASELINE",
        "ml_status": "EXPERIMENTAL_VALIDATED" if audit.sufficient_for_ml else "EXPERIMENTAL_INSUFFICIENT_DATA",
        "audit": audit,
        "baseline_metrics": baseline_metrics,
        "lightgbm_metrics": lgb_metrics,
    }


def audit_repository_fixtures() -> dict[str, Any]:
    """Inspect current canonical fixtures in backend/app/data/fixtures/ for ML readiness."""
    routes_data = load_routes_fixture()
    updates = load_sample_updates()
    routes = routes_data.get("routes", {})
    total_sections = sum(len(r.get("sections", [])) for r in routes.values())
    disruption_prone = sum(
        1
        for r in routes.values()
        for sec in r.get("sections", [])
        if sec.get("is_disruption_prone")
    )

    # Check baseline sanity across all 91 fixture sections at nominal (clear) conditions.
    sanity_rows = [
        {
            "section_id": sec["section_id"],
            "from_station": sec["from_station"],
            "to_station": sec["to_station"],
            "scheduled_runtime_minutes": sec["scheduled_runtime_minutes"],
            "min_runtime_minutes": sec["min_runtime_minutes"],
            "max_runtime_minutes": sec["max_runtime_minutes"],
            "train_type": route.get("train_type", "Exp"),
            "is_disruption_prone": sec.get("is_disruption_prone", False),
            TARGET_COLUMN: sec["scheduled_runtime_minutes"],
        }
        for route in routes.values()
        for sec in route.get("sections", [])
    ]
    baseline_fixture_check = evaluate_baseline_predictions(sanity_rows)

    return {
        "route_count": len(routes),
        "total_sections": total_sections,
        "disruption_prone_sections": disruption_prone,
        "historical_sample_updates": len(updates),
        "training_audit": audit_training_dataset([]),
        "baseline_scheduled_consistency": baseline_fixture_check,
    }


def audit_national_schedule_fixtures() -> dict[str, Any]:
    """Verify baseline predictor consistency across all national trains/sections."""
    from app.services.schedule_engine import get_schedule_index

    idx = get_schedule_index()
    sanity_rows: list[dict[str, Any]] = []
    fog_corridor_sections = 0

    for train in idx.trains:
        stops = train.stops
        for pos in range(1, len(stops)):
            prev_stop = stops[pos - 1]
            curr_stop = stops[pos]
            sec_rt = max(1.0, float(curr_stop.arr_min - prev_stop.dep_min))
            is_fog = bool(prev_stop.is_fog_corridor or curr_stop.is_fog_corridor)
            if is_fog:
                fog_corridor_sections += 1
            sanity_rows.append(
                {
                    "section_id": f"{train.train_id}_{prev_stop.station_code}_{curr_stop.station_code}",
                    "from_station": prev_stop.station_code,
                    "to_station": curr_stop.station_code,
                    "scheduled_runtime_minutes": sec_rt,
                    "min_runtime_minutes": max(1.0, round(sec_rt * 0.85, 1)),
                    "max_runtime_minutes": max(sec_rt * 1.4, sec_rt + 45.0),
                    "train_type": train.train_type,
                    "is_disruption_prone": is_fog,
                    "is_fog_corridor": is_fog,
                    TARGET_COLUMN: sec_rt,
                }
            )

    baseline_national_check = evaluate_baseline_predictions(sanity_rows)
    return {
        "station_count": len(idx.stations),
        "train_count": len(idx.trains),
        "total_sections": len(sanity_rows),
        "fog_corridor_sections": fog_corridor_sections,
        "baseline_scheduled_consistency": baseline_national_check,
    }


if __name__ == "__main__":
    summary = audit_repository_fixtures()
    national_summary = audit_national_schedule_fixtures()
    print(
        json.dumps(
            {
                "canonical_fixtures": {
                    "route_count": summary["route_count"],
                    "total_sections": summary["total_sections"],
                    "disruption_prone_sections": summary["disruption_prone_sections"],
                    "historical_sample_updates": summary["historical_sample_updates"],
                    "baseline_scheduled_consistency": summary["baseline_scheduled_consistency"].__dict__,
                },
                "national_schedule": {
                    "station_count": national_summary["station_count"],
                    "train_count": national_summary["train_count"],
                    "total_sections": national_summary["total_sections"],
                    "fog_corridor_sections": national_summary["fog_corridor_sections"],
                    "baseline_scheduled_consistency": national_summary["baseline_scheduled_consistency"].__dict__,
                },
                "active_predictor": "BASELINE",
                "ml_status": "EXPERIMENTAL_NOT_TRAINED (no empirical multi-journey historical section dataset)",
            },
            indent=2,
        )
    )
