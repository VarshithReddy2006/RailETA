"""Regression tests for Day 3 Block 4A: Explanation Engine (`explanation.py`)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.ml.predictor import SectionPrediction
from app.schemas import (
    ExplanationDriver,
    FreshnessStatus,
    PredictionMethod,
    SourceProvenance,
    SourceType,
)
from app.services.data_provider import get_route_for_journey
from app.services.explanation import generate_explanation
from app.services.propagation import propagate_route
from app.services.scenario_adapter import apply_scenario


def _sim_provenance(*, stale: bool = False) -> SourceProvenance:
    return SourceProvenance(
        type=SourceType.SIMULATED,
        name="RailETA Scenario Simulator",
        observed_at=None,
        retrieved_at=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
        freshness=FreshnessStatus.STALE if stale else FreshnessStatus.NOT_APPLICABLE,
        age_minutes=None,
    )


def test_explanation_always_returns_at_least_three_drivers_even_on_clear_baseline() -> None:
    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    prop = propagate_route(route, initial_delay_minutes=0, disruption_factor=1.0, seed=42)
    drivers = generate_explanation(prop, _sim_provenance())

    assert len(drivers) >= 3
    assert all(isinstance(d, ExplanationDriver) for d in drivers)
    assert drivers[0].factor == "Initial Delay Anchor"
    assert drivers[0].impact_label == "+0 min"
    assert any("SIMULATED" in d.impact_label for d in drivers)
    assert any(d.factor == "Model Method & Limitations" for d in drivers)


def test_explanation_captures_disruption_stale_and_provenance_accurately() -> None:
    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    sc = apply_scenario(
        "12728",
        preset_id="winter_fog",
        origin_station="HYB",
        destination_station="VSKP",
        journey_date=date(2026, 12, 18),
        simulate_stale=True,
    )
    prop = propagate_route(
        route,
        latest_update=sc.update,
        initial_delay_minutes=sc.initial_delay_minutes,
        disruption_factor=sc.disruption_factor,
        is_stale=True,
        seed=42,
    )
    live_stale_prov = SourceProvenance(
        type=SourceType.HISTORICAL,
        name="Archived Replay Fixture",
        observed_at=datetime(2026, 12, 18, 11, 30, tzinfo=timezone.utc),
        retrieved_at=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
        freshness=FreshnessStatus.STALE,
        age_minutes=30.0,
    )
    drivers = generate_explanation(prop, live_stale_prov)

    assert len(drivers) >= 4
    assert drivers[0].impact_label == "+35 min"
    assert any(d.factor == "Corridor Disruption Factor" and d.impact_label == "1.25x" for d in drivers)
    freshness_driver = next(d for d in drivers if d.factor == "Data Provenance & Freshness")
    assert "STALE" in freshness_driver.impact_label
    assert "30.0 min" in freshness_driver.description
    assert "widened" in freshness_driver.description.lower()


def test_explanation_handles_ml_method_and_fallback_warnings_and_is_deterministic() -> None:
    route = get_route_for_journey("12728", "HYB", "SC", date(2026, 12, 18))
    prop = propagate_route(
        route,
        initial_delay_minutes=12,
        disruption_factor=1.0,
        enable_ml=True,
        model_path="/nonexistent/model.joblib",
        seed=42,
    )
    assert "ML_FALLBACK_TO_BASELINE" in prop.warnings

    drivers_a = generate_explanation(prop, _sim_provenance())
    drivers_b = generate_explanation(prop, _sim_provenance())
    assert drivers_a == drivers_b

    method_driver = next(d for d in drivers_a if d.factor == "Model Method & Limitations")
    assert "fell back safely to baseline" in method_driver.description.lower()

    # Also verify LIGHTGBM_QUANTILE branch formatting
    ml_prop = prop.__class__(
        arrival=prop.arrival,
        sections=prop.sections,
        method=PredictionMethod.LIGHTGBM_QUANTILE,
        model_version="lgbm-quantile-exp-v1.0",
        warnings=prop.warnings,
        anchor_station=prop.anchor_station,
        anchor_delay_minutes=prop.anchor_delay_minutes,
        disruption_factor=prop.disruption_factor,
        num_samples=prop.num_samples,
        disrupted_section_count=prop.disrupted_section_count,
        total_intermediate_dwell_minutes=prop.total_intermediate_dwell_minutes,
        section_predictions=[
            SectionPrediction(
                runtime_p10_minutes=18.0,
                runtime_p50_minutes=20.0,
                runtime_p90_minutes=24.0,
                method=PredictionMethod.LIGHTGBM_QUANTILE,
                model_version="lgbm-quantile-exp-v1.0",
            )
        ],
    )
    ml_drivers = generate_explanation(ml_prop, _sim_provenance())
    ml_method_driver = next(d for d in ml_drivers if d.factor == "Model Method & Limitations")
    assert ml_method_driver.impact_label == "LIGHTGBM_QUANTILE"
    assert "Experimental LightGBM quantile models" in ml_method_driver.description
