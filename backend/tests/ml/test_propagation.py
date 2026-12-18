"""Unit & integration tests for route-level Monte Carlo delay propagation."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.ml.predictor import SectionContext, predict_section
from app.schemas import CanonicalUpdate, PredictionMethod, RiskBand, SourceType
from app.services.connection_risk import evaluate_connection_risk
from app.services.data_provider import get_route_for_journey
from app.services.propagation import PropagationError, propagate_route
from app.services.scenario_adapter import apply_scenario


def test_multi_section_propagation_quantiles_and_dwell_handling() -> None:
    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    res = propagate_route(
        route,
        initial_delay_minutes=20,
        disruption_factor=1.15,
        num_samples=600,
        seed=42,
    )

    assert res.method == PredictionMethod.BASELINE
    assert len(res.sections) == len(route["stops"]) == 20
    assert res.sections[0].dwell_minutes == 0
    assert res.sections[-1].dwell_minutes == 0
    assert any(s.dwell_minutes > 0 for s in res.sections[1:-1])
    assert "SECTION_SAMPLES_INDEPENDENT" in res.warnings

    assert res.arrival.p10 <= res.arrival.p50 <= res.arrival.p90
    for stop in res.sections:
        assert stop.predicted_p10 <= stop.predicted_p50 <= stop.predicted_p90
        assert stop.scheduled_arrival.tzinfo == timezone.utc
        assert stop.predicted_p50.tzinfo == timezone.utc


def test_route_monte_carlo_does_not_simply_sum_segment_quantiles() -> None:
    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    res = propagate_route(route, initial_delay_minutes=0, disruption_factor=1.0, num_samples=1000, seed=42)

    summed_spread = 0.0
    for sec, stop in zip(route["sections"], route["stops"][:-1]):
        sp = predict_section(
            SectionContext(
                section_id=sec["section_id"],
                from_station=sec["from_station"],
                to_station=sec["to_station"],
                scheduled_runtime_minutes=sec["scheduled_runtime_minutes"],
                min_runtime_minutes=sec["min_runtime_minutes"],
                max_runtime_minutes=sec["max_runtime_minutes"],
                is_disruption_prone=sec["is_disruption_prone"],
                is_fog_corridor=bool(stop.get("is_fog_corridor", False)),
            ),
            enable_ml=False,
        )
        summed_spread += sp.runtime_p90_minutes - sp.runtime_p10_minutes

    route_spread = (res.arrival.p90 - res.arrival.p10).total_seconds() / 60.0
    # Independent Monte Carlo route spread must be strictly narrower than naive quantile sum.
    assert route_spread < summed_spread


def test_single_section_and_intermediate_observed_reanchoring() -> None:
    short_route = get_route_for_journey("12728", "HYB", "SC", date(2026, 12, 18))
    short_res = propagate_route(short_route, initial_delay_minutes=15, num_samples=200, seed=7)
    assert len(short_res.sections) == 2
    assert short_res.arrival.p10 <= short_res.arrival.p50 <= short_res.arrival.p90

    full_route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    # Observed 5-minute delay at intermediate station KZJ (index 2)
    kzj_update = CanonicalUpdate(
        train_id="12728",
        station_code="KZJ",
        observed_at=datetime(2026, 12, 18, 14, 5, tzinfo=timezone.utc),
        scheduled_arrival=datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc),
        actual_or_reported_arrival=datetime(2026, 12, 18, 14, 5, tzinfo=timezone.utc),
        delay_minutes=5,
        source_type=SourceType.HISTORICAL,
        source_name="Replay Fixture",
        retrieved_at=datetime(2026, 12, 18, 14, 10, tzinfo=timezone.utc),
    )
    reanchored = propagate_route(full_route, latest_update=kzj_update, num_samples=400, seed=42)
    assert reanchored.anchor_station == "KZJ"
    assert reanchored.anchor_delay_minutes == 5
    kzj_stop = reanchored.sections[2]
    assert kzj_stop.station_code == "KZJ"
    # At the observed anchor station itself, P10 == P50 == P90 == reported arrival
    assert kzj_stop.predicted_p10 == kzj_stop.predicted_p50 == kzj_stop.predicted_p90
    assert kzj_stop.delay_minutes_p50 == 5


def test_reproducibility_and_scenario_connection_risk_bands() -> None:
    route = get_route_for_journey("12728", "HYB", "VSKP", date(2026, 12, 18))
    # Connecting train 17240 departs VSKP at 07:10 IST (01:40Z) with M = 25 min
    conn_dep = datetime(2026, 12, 19, 1, 40, tzinfo=timezone.utc)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)

    expected = {
        "clear": RiskBand.SAFE,
        "moderate_delay": RiskBand.AT_RISK,
        "winter_fog": RiskBand.AT_RISK,
        "severe_fog": RiskBand.HIGH_RISK,
    }
    for preset_id, expected_band in expected.items():
        sc = apply_scenario(
            "12728",
            preset_id=preset_id,
            origin_station="HYB",
            destination_station="VSKP",
            journey_date=date(2026, 12, 18),
        )
        run1 = propagate_route(
            route,
            latest_update=sc.update,
            initial_delay_minutes=sc.initial_delay_minutes,
            disruption_factor=sc.disruption_factor,
            is_stale=sc.simulate_stale,
        )
        run2 = propagate_route(
            route,
            latest_update=sc.update,
            initial_delay_minutes=sc.initial_delay_minutes,
            disruption_factor=sc.disruption_factor,
            is_stale=sc.simulate_stale,
        )
        assert run1.arrival == run2.arrival
        assert run1.sections == run2.sections

        assessment = evaluate_connection_risk(run1.arrival, conn_dep, 25, now=now)
        assert assessment.risk_band == expected_band


def test_propagation_rejects_invalid_inputs() -> None:
    route = get_route_for_journey("12728", "HYB", "SC", date(2026, 12, 18))
    with pytest.raises(PropagationError):
        propagate_route(route, num_samples=10)
    with pytest.raises(PropagationError):
        propagate_route(route, disruption_factor=6.0)
    with pytest.raises(PropagationError):
        propagate_route({"stops": [], "sections": []})
