"""Unit tests for Phase 2E (T2): alternatives ranker and scenario adapter."""

from datetime import date, datetime, timezone

import pytest

from app.schemas import ArrivalQuantiles, FreshnessStatus, SourceType
from app.services.alternatives import AlternativesError, get_alternatives
from app.services.scenario_adapter import ScenarioError, apply_scenario


def test_alternatives_filters_infeasible_and_ranks_safe_by_earliest_arrival() -> None:
    # Incoming 12728 arrives VSKP late on 2026-12-19:
    # P50 = 06:55 IST (01:25Z), P90 = 07:20 IST (01:50Z), M = 25 min
    # Cutoffs: P50+M = 07:20 IST, P90+M = 07:45 IST
    arrival = ArrivalQuantiles(
        scheduled_at=datetime(2026, 12, 19, 0, 20, tzinfo=timezone.utc),  # 05:50 IST
        p10=datetime(2026, 12, 19, 1, 5, tzinfo=timezone.utc),            # 06:35 IST
        p50=datetime(2026, 12, 19, 1, 25, tzinfo=timezone.utc),           # 06:55 IST
        p90=datetime(2026, 12, 19, 1, 50, tzinfo=timezone.utc),           # 07:20 IST
    )
    now = datetime(2026, 12, 19, 0, 30, tzinfo=timezone.utc)  # 06:00 IST

    alts = get_alternatives(
        arrival=arrival,
        destination_station="vskp",
        minimum_transfer_minutes=25,
        now=now,
        exclude_train_id="12728",
    )

    ids = [a.train_id for a in alts]
    # 17240 (07:10 IST) is HIGH_RISK (< 07:20 IST) and must be excluded.
    assert "17240" not in ids
    # SAFE trains (57226, 08569, 12889) rank ahead of AT_RISK 17016 (07:35 IST).
    # Among SAFE trains, 57226 (duration 580m) arrives earliest -> ranked first.
    assert ids[0] == "57226"
    assert ids[-1] == "17016"
    assert alts[-1].buffer_after_p90_minutes == -10
    assert alts[0].buffer_after_p90_minutes >= 0
    for alt in alts:
        assert alt.source_name
        assert alt.retrieved_at.tzinfo == timezone.utc


def test_alternatives_excludes_departed_and_handles_empty_station() -> None:
    arrival = ArrivalQuantiles(
        scheduled_at=datetime(2026, 12, 19, 0, 20, tzinfo=timezone.utc),
        p10=datetime(2026, 12, 19, 0, 25, tzinfo=timezone.utc),
        p50=datetime(2026, 12, 19, 0, 30, tzinfo=timezone.utc),
        p90=datetime(2026, 12, 19, 0, 40, tzinfo=timezone.utc),
    )
    # now is 12:00 IST (06:30Z) -> all VSKP fixtures (07:10..10:05 IST) have departed
    late_now = datetime(2026, 12, 19, 6, 30, tzinfo=timezone.utc)
    assert get_alternatives(arrival, "VSKP", 25, now=late_now) == []

    # Unknown station returns empty list without crashing
    assert get_alternatives(arrival, "UNKNOWN", 25, now=datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)) == []

    with pytest.raises(AlternativesError):
        get_alternatives(arrival, "VSKP", 25, now=datetime(2026, 12, 19, 0, 0))  # naive now


def test_apply_scenario_presets_and_provenance_immutability() -> None:
    fog = apply_scenario(
        train_id="12728",
        preset_id="winter_fog",
        origin_station="HYB",
        destination_station="VSKP",
        journey_date=date(2026, 12, 18),
        retrieved_at=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
    )
    assert fog.initial_delay_minutes == 35
    assert fog.disruption_factor == 1.25
    assert fog.update.source_type == SourceType.SIMULATED
    assert fog.provenance.type == SourceType.SIMULATED
    assert fog.provenance.freshness == FreshnessStatus.NOT_APPLICABLE
    assert "SIMULATED_INPUT" in fog.update.quality_flags
    assert "SIMULATED_INPUT" in fog.warnings
    assert fog.update.station_code == "HYB"
    assert fog.update.scheduled_arrival is not None

    # Custom overrides + simulate_stale=True must never turn SIMULATED into LIVE
    custom = apply_scenario(
        train_id="12302",
        delay_minutes=50,
        disruption_factor=1.4,
        preset_id="moderate_delay",
        simulate_stale=True,
    )
    assert custom.initial_delay_minutes == 50
    assert custom.disruption_factor == 1.4
    assert custom.update.source_type == SourceType.SIMULATED
    assert custom.provenance.type == SourceType.SIMULATED
    assert custom.provenance.freshness == FreshnessStatus.STALE
    assert {"SIMULATED_INPUT", "STALE"}.issubset(custom.update.quality_flags)
    assert "STALE_OBSERVATION" in custom.warnings


def test_apply_scenario_rejects_invalid_inputs() -> None:
    with pytest.raises(ScenarioError):
        apply_scenario("12728", preset_id="nonexistent_preset")

    with pytest.raises(ScenarioError):
        apply_scenario("12728", delay_minutes=-5)

    with pytest.raises(ScenarioError):
        apply_scenario("12728", delay_minutes=20, disruption_factor=10.0)
