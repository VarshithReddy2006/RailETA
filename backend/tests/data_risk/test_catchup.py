"""Unit tests for the downstream catch-up stop estimator."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.schemas import (
    ArrivalQuantiles,
    FreshnessStatus,
    JourneyPlanResponse,
    PredictionMethod,
    SourceProvenance,
    SourceType,
    StationPropagation,
)
from app.services.catchup import find_catchup_options, haversine_km


def _make_journey(
    sections: list[StationPropagation], *, source_type: SourceType = SourceType.SIMULATED
) -> JourneyPlanResponse:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    dest = sections[-1]
    return JourneyPlanResponse(
        journey_id="jr_catchup_test",
        train_id="12728",
        origin_station=sections[0].station_code,
        destination_station=dest.station_code,
        journey_date=sections[0].scheduled_arrival.date(),
        source=SourceProvenance(
            type=source_type,
            name="Test Fixture",
            retrieved_at=now,
            freshness=FreshnessStatus.FRESH,
        ),
        arrival=ArrivalQuantiles(
            scheduled_at=dest.scheduled_arrival,
            p10=dest.predicted_p10,
            p50=dest.predicted_p50,
            p90=dest.predicted_p90,
        ),
        sections=sections,
        method=PredictionMethod.BASELINE,
        model_version="baseline-v1.0",
    )


def _stop(
    code: str,
    name: str,
    lat: float | None,
    lng: float | None,
    base: datetime,
    p10_min: int,
    p50_min: int,
    p90_min: int,
) -> StationPropagation:
    return StationPropagation(
        station_code=code,
        station_name=name,
        scheduled_arrival=base + timedelta(minutes=p50_min),
        predicted_p10=base + timedelta(minutes=p10_min),
        predicted_p50=base + timedelta(minutes=p50_min),
        predicted_p90=base + timedelta(minutes=p90_min),
        dwell_minutes=2,
        delay_minutes_p50=0,
        lat=lat,
        lng=lng,
    )


def test_haversine_known_distance_hyb_to_kzj():
    dist = haversine_km(17.392, 78.556, 17.971, 79.506)
    assert 110.0 < dist < 130.0


def test_finds_nearest_reachable_stop_using_p10():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    # ~10 km apart => ~12.5 km road => ~19 min road + 15 min buffer = 34 min needed.
    # P10 is +45 min so it's catchable with 11 min margin.
    sections = [
        _stop("STA", "Start", 17.40, 78.50, base, 0, 0, 0),
        _stop("STB", "Next Stop", 17.49, 78.50, base, 45, 55, 70),
        _stop("STC", "Far Stop", 17.60, 78.50, base, 120, 130, 150),
    ]
    res = find_catchup_options(_make_journey(sections), now=base)
    assert res["kind"] == "catch_up"
    assert res["estimate_disclaimer"] is True
    assert res["no_show_warning"] is False
    top = res["options"][0]
    assert top["station_code"] == "STB"
    assert top["stops_ahead"] == 1
    assert top["berth_risk"] == "LOW"
    assert top["margin_minutes"] >= 0


def test_skips_unreachable_near_stop_using_conservative_p10_and_flags_no_show():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    # STB is ~10 km away (needs ~34 min). P50 is 60 min (looks reachable), but P10 is 25 min (unreachable!).
    sections = [
        _stop("STA", "Start", 17.40, 78.50, base, 0, 0, 0),
        _stop("STB", "Tight Stop", 17.49, 78.50, base, 25, 60, 90),
        _stop("STC", "Second Stop", 17.60, 78.50, base, 120, 135, 160),
    ]
    res = find_catchup_options(_make_journey(sections), now=base)
    assert res["kind"] == "catch_up"
    assert res["no_show_warning"] is True
    top = res["options"][0]
    assert top["station_code"] == "STC"
    assert top["stops_ahead"] == 2
    assert top["berth_risk"] == "HIGH"


def test_explicit_missed_station_code_starts_after_that_stop():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    sections = [
        _stop("STA", "Start", 17.40, 78.50, base, 0, 0, 0),
        _stop("STB", "Mid Stop", 17.50, 78.50, base, 30, 35, 45),
        _stop("STC", "Later Stop", 17.60, 78.50, base, 120, 130, 150),
    ]
    res = find_catchup_options(_make_journey(sections), missed_station_code="stb", now=base + timedelta(minutes=30))
    assert res["kind"] == "catch_up"
    assert res["missed_station"] == "STB"
    assert res["options"][0]["station_code"] == "STC"
    assert res["options"][0]["stops_ahead"] == 1


def test_missing_coordinates_returns_no_catchup_data():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    sections = [
        _stop("STA", "Start", None, None, base, 0, 0, 0),
        _stop("STB", "Next", 17.50, 78.50, base, 90, 95, 110),
    ]
    res = find_catchup_options(_make_journey(sections), now=base)
    assert res["kind"] == "no_catchup_data"


def test_no_feasible_stop_returns_no_catchup():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    # ~111 km away => ~139 km road => ~209 min needed, train P10 arrives in only 90 min.
    sections = [
        _stop("STA", "Start", 17.00, 78.50, base, 0, 0, 0),
        _stop("STB", "Far", 18.00, 78.50, base, 90, 95, 110),
    ]
    res = find_catchup_options(_make_journey(sections), now=base, include_alternatives=False)
    assert res["kind"] == "no_catchup"
    assert res["estimate_disclaimer"] is True
    assert res["next_closest_stop"]["station_code"] == "STB"
    assert res["next_closest_stop"]["margin_minutes"] < 0
    assert res["alternative_trains"] == []


def test_find_later_same_corridor_trains_prefers_same_day():
    from app.services.catchup import find_later_same_corridor_trains

    # Morning in IST so multiple same-day HYB -> VSKP trains exist in the 5,197-train index.
    morning_utc = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)  # 06:30 IST
    alts = find_later_same_corridor_trains(
        "HYB",
        "VSKP",
        morning_utc,
        exclude_train_id="12728",
        max_results=3,
    )
    assert len(alts) >= 1
    assert all(a["train_id"] != "12728" for a in alts)
    assert all(a["from_station"] == "HYB" and a["to_station"] == "VSKP" for a in alts)
    # Same-day options must appear before any next-day options.
    seen_next_day = False
    for a in alts:
        if not a["same_day"]:
            seen_next_day = True
        else:
            assert not seen_next_day


def test_past_fixture_anchors_to_origin_when_now_omitted():
    past = datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
    sections = [
        _stop("STA", "Start", 17.40, 78.50, past, 0, 0, 0),
        _stop("STB", "Next", 17.49, 78.50, past, 60, 65, 80),
    ]
    res = find_catchup_options(_make_journey(sections))
    assert res["kind"] == "catch_up"
    assert res["relative_to_origin"] is True


def test_invalid_parameters_raise_value_error():
    base = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    sections = [
        _stop("STA", "Start", 17.40, 78.50, base, 0, 0, 0),
        _stop("STB", "Next", 17.49, 78.50, base, 60, 65, 80),
    ]
    with pytest.raises(ValueError):
        find_catchup_options(_make_journey(sections), avg_road_kmh=0)
    with pytest.raises(ValueError):
        find_catchup_options(_make_journey(sections), road_distance_factor=0.9)
    with pytest.raises(ValueError):
        find_catchup_options(_make_journey(sections), station_buffer_minutes=-1)
