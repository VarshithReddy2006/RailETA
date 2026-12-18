"""Unit tests for section runtime predictor, bounds, staleness, and ML fallback."""

from __future__ import annotations

import pytest

from app.ml.predictor import (
    BASELINE_MODEL_VERSION,
    PredictionError,
    SectionContext,
    _predict_ml_quantiles,
    predict_section,
)
from app.schemas import PredictionMethod
from app.services.data_provider import load_routes_fixture


def test_baseline_predictions_respect_fixture_bounds_and_ordering() -> None:
    routes = load_routes_fixture()["routes"]
    for route in routes.values():
        for sec in route["sections"]:
            pred = predict_section(
                SectionContext(
                    section_id=sec["section_id"],
                    from_station=sec["from_station"],
                    to_station=sec["to_station"],
                    scheduled_runtime_minutes=sec["scheduled_runtime_minutes"],
                    min_runtime_minutes=sec["min_runtime_minutes"],
                    max_runtime_minutes=sec["max_runtime_minutes"],
                    is_disruption_prone=sec["is_disruption_prone"],
                ),
                enable_ml=False,
            )
            assert pred.method == PredictionMethod.BASELINE
            assert pred.model_version == BASELINE_MODEL_VERSION
            assert sec["min_runtime_minutes"] <= pred.runtime_p10_minutes
            assert pred.runtime_p10_minutes <= pred.runtime_p50_minutes <= pred.runtime_p90_minutes
            assert pred.runtime_p90_minutes <= sec["max_runtime_minutes"]


def test_disruption_and_stale_widen_uncertainty() -> None:
    base_ctx = SectionContext(
        section_id="12728_KMT_BZA",
        from_station="KMT",
        to_station="BZA",
        scheduled_runtime_minutes=113.0,
        min_runtime_minutes=96.0,
        max_runtime_minutes=282.0,
        is_disruption_prone=True,
        is_fog_corridor=True,
    )
    clear_pred = predict_section(base_ctx, enable_ml=False)
    fog_pred = predict_section(
        SectionContext(**{**base_ctx.__dict__, "disruption_factor": 1.4}),
        enable_ml=False,
    )
    stale_pred = predict_section(
        SectionContext(**{**base_ctx.__dict__, "is_stale": True}),
        enable_ml=False,
    )

    assert fog_pred.runtime_p50_minutes > clear_pred.runtime_p50_minutes
    assert (fog_pred.runtime_p90_minutes - fog_pred.runtime_p10_minutes) > (
        clear_pred.runtime_p90_minutes - clear_pred.runtime_p10_minutes
    )
    assert "STALE_WIDENED_UNCERTAINTY" in stale_pred.warnings
    assert (stale_pred.runtime_p90_minutes - stale_pred.runtime_p10_minutes) > (
        clear_pred.runtime_p90_minutes - clear_pred.runtime_p10_minutes
    )


def test_invalid_section_inputs_are_rejected() -> None:
    with pytest.raises(PredictionError):
        predict_section(
            SectionContext(
                section_id="BAD",
                from_station="A",
                to_station="B",
                scheduled_runtime_minutes=-5.0,
            )
        )
    with pytest.raises(PredictionError):
        predict_section(
            SectionContext(
                section_id="BAD",
                from_station="A",
                to_station="B",
                scheduled_runtime_minutes=20.0,
                min_runtime_minutes=30.0,
                max_runtime_minutes=25.0,
            )
        )
    with pytest.raises(PredictionError):
        predict_section(
            SectionContext(
                section_id="BAD",
                from_station="A",
                to_station="B",
                scheduled_runtime_minutes=20.0,
                disruption_factor=9.0,
            )
        )


def test_missing_or_corrupt_ml_artifact_falls_back_to_baseline(tmp_path) -> None:
    ctx = SectionContext(
        section_id="12728_HYB_SC",
        from_station="HYB",
        to_station="SC",
        scheduled_runtime_minutes=20.0,
        min_runtime_minutes=17.0,
        max_runtime_minutes=50.0,
    )
    missing = predict_section(ctx, enable_ml=True, model_path=tmp_path / "does_not_exist.joblib")
    assert missing.method == PredictionMethod.BASELINE
    assert "ML_FALLBACK_TO_BASELINE" in missing.warnings

    bad_file = tmp_path / "corrupt.json"
    bad_file.write_text("{not-valid-json", encoding="utf-8")
    corrupt = predict_section(ctx, enable_ml=True, model_path=bad_file)
    assert corrupt.method == PredictionMethod.BASELINE
    assert "ML_FALLBACK_TO_BASELINE" in corrupt.warnings


def test_ml_quantile_crossing_is_repaired_and_clamped() -> None:
    class _FixedPredictor:
        def __init__(self, value: float) -> None:
            self.value = value

        def predict(self, frame):
            return [self.value]

    ctx = SectionContext(
        section_id="12728_HYB_SC",
        from_station="HYB",
        to_station="SC",
        scheduled_runtime_minutes=20.0,
        min_runtime_minutes=17.0,
        max_runtime_minutes=50.0,
    )
    # Deliberately crossed quantiles: q10=28 > q50=22 > q90=19
    artifact = {
        "model_version": "lgbm-test-v0",
        "experimental": True,
        "models": {
            "q10": _FixedPredictor(28.0),
            "q50": _FixedPredictor(22.0),
            "q90": _FixedPredictor(19.0),
        },
    }
    pred = _predict_ml_quantiles(ctx, artifact, min_rt=17.0, max_rt=50.0)
    assert pred.method == PredictionMethod.LIGHTGBM_QUANTILE
    assert pred.runtime_p10_minutes == 19.0
    assert pred.runtime_p50_minutes == 22.0
    assert pred.runtime_p90_minutes == 28.0
    assert "QUANTILE_CROSSING_REPAIRED" in pred.warnings
    assert "EXPERIMENTAL_ML_MODEL" in pred.warnings
