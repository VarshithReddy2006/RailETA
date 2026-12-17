"""Unit tests for Phase 1D (T1-A): canonical fixtures, data_provider normalization, and provenance."""

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.schemas import FreshnessStatus, SourceType, TransferSource
from app.services.data_provider import (
    RecordValidationError,
    RouteNotFoundError,
    compute_source_provenance,
    get_route_for_journey,
    get_station_transfer_config,
    get_train_updates,
    load_alternatives_fixture,
    load_csv_updates,
    load_routes_fixture,
    load_sample_updates,
    load_scenarios_fixture,
    normalize_update,
)


def test_canonical_fixtures_load_and_contain_golden_corridors() -> None:
    routes = load_routes_fixture()
    scenarios = load_scenarios_fixture()
    alts = load_alternatives_fixture()
    sample_updates = load_sample_updates()

    assert {"12728", "12302", "DEMO-101"}.issubset(routes["routes"].keys())
    assert set(scenarios["presets"].keys()) == {
        "clear",
        "moderate_delay",
        "winter_fog",
        "severe_fog",
    }
    assert "VSKP" in alts["alternatives_by_station"]
    assert "HWH" in alts["alternatives_by_station"]
    assert len(sample_updates) >= 2


def test_get_route_for_journey_resolves_full_and_partial_segments() -> None:
    full_route = get_route_for_journey("12728", "hyb", "vskp", date(2026, 12, 18))
    assert full_route["origin_station"] == "HYB"
    assert full_route["destination_station"] == "VSKP"
    assert full_route["stops"][0]["station_code"] == "HYB"
    assert full_route["stops"][-1]["station_code"] == "VSKP"
    assert len(full_route["sections"]) == len(full_route["stops"]) - 1
    assert full_route["stops"][0]["scheduled_arrival"].tzinfo == timezone.utc

    partial = get_route_for_journey("12728", "HYB", "BZA", date(2026, 12, 18))
    assert partial["stops"][0]["station_code"] == "HYB"
    assert partial["stops"][-1]["station_code"] == "BZA"
    assert partial["stops"][-1]["dwell_minutes"] == 0
    assert len(partial["sections"]) == len(partial["stops"]) - 1


def test_get_route_for_journey_rejects_unknown_or_reversed_routes() -> None:
    with pytest.raises(RouteNotFoundError):
        get_route_for_journey("99999", "HYB", "VSKP", date(2026, 12, 18))

    with pytest.raises(RouteNotFoundError):
        get_route_for_journey("12728", "VSKP", "HYB", date(2026, 12, 18))


def test_normalize_update_preserves_provenance_and_freshness_boundary() -> None:
    # Exactly 15 minutes old -> FRESH
    fresh = normalize_update(
        {
            "train_id": " 12728 ",
            "station_code": " bza ",
            "observed_at": "2026-12-18T18:00:00+05:30",
            "delay_minutes": 12,
            "source_type": "LIVE",
            "source_name": "Approved Feed",
            "retrieved_at": "2026-12-18T18:15:00+05:30",
            "quality_flags": [],
        }
    )
    assert fresh.train_id == "12728"
    assert fresh.station_code == "BZA"
    assert fresh.observed_at.tzinfo == timezone.utc
    assert fresh.retrieved_at > fresh.observed_at
    assert "STALE" not in fresh.quality_flags

    prov_fresh = compute_source_provenance([fresh], retrieved_at=fresh.retrieved_at)
    assert prov_fresh.type == SourceType.LIVE
    assert prov_fresh.freshness == FreshnessStatus.FRESH
    assert prov_fresh.age_minutes == 15.0

    # 15m01s old -> STALE
    stale = normalize_update(
        {
            "train_id": "12728",
            "station_code": "BZA",
            "observed_at": "2026-12-18T18:00:00Z",
            "delay_minutes": 12,
            "source_type": "LIVE",
            "source_name": "Approved Feed",
            "retrieved_at": "2026-12-18T18:15:01Z",
            "quality_flags": [],
        }
    )
    assert "STALE" in stale.quality_flags
    prov_stale = compute_source_provenance([stale], retrieved_at=stale.retrieved_at)
    assert prov_stale.freshness == FreshnessStatus.STALE


def test_normalize_update_rejects_malformed_naive_and_contradictory_records() -> None:
    with pytest.raises(RecordValidationError):
        normalize_update(
            {
                "train_id": "12728",
                "station_code": "BZA",
                "observed_at": "2026-12-18T18:00:00",  # naive timestamp
                "delay_minutes": 10,
                "source_type": "LIVE",
                "source_name": "Feed",
                "retrieved_at": "2026-12-18T18:05:00Z",
            }
        )

    with pytest.raises(RecordValidationError):
        normalize_update(
            {
                "train_id": "12728",
                "station_code": "BZA",
                "observed_at": "2026-12-18T18:10:00Z",  # after retrieved_at
                "delay_minutes": 10,
                "source_type": "LIVE",
                "source_name": "Feed",
                "retrieved_at": "2026-12-18T18:05:00Z",
            }
        )

    with pytest.raises(RecordValidationError):
        normalize_update(
            {
                "train_id": "12728",
                "station_code": "BZA",
                "observed_at": "2026-12-18T18:05:00Z",
                "scheduled_arrival": "2026-12-18T17:00:00Z",
                "actual_or_reported_arrival": "2026-12-18T17:45:00Z",  # 45m delta vs 5m claimed
                "delay_minutes": 5,
                "source_type": "LIVE",
                "source_name": "Feed",
                "retrieved_at": "2026-12-18T18:06:00Z",
            }
        )


def test_simulated_and_unavailable_provenance_never_claim_live() -> None:
    sim_update = normalize_update(
        {
            "train_id": "12728",
            "station_code": "HYB",
            "observed_at": "2026-12-18T12:00:00Z",
            "delay_minutes": 35,
            "source_type": "SIMULATED",
            "source_name": "Scenario Lab",
            "retrieved_at": "2026-12-18T12:00:00Z",
        }
    )
    assert "SIMULATED_INPUT" in sim_update.quality_flags
    prov = compute_source_provenance([sim_update], retrieved_at=sim_update.retrieved_at)
    assert prov.type == SourceType.SIMULATED
    assert prov.freshness == FreshnessStatus.NOT_APPLICABLE

    unavail = compute_source_provenance([], retrieved_at=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc))
    assert unavail.freshness == FreshnessStatus.UNAVAILABLE
    assert unavail.observed_at is None


def test_csv_loader_and_station_transfer_and_train_updates(tmp_path: Path) -> None:
    csv_file = tmp_path / "updates.csv"
    csv_file.write_text(
        "train_id,station_code,observed_at,scheduled_arrival,actual_or_reported_arrival,delay_minutes,source_type,source_name,retrieved_at,quality_flags\n"
        "12728,KZJ,2026-12-18T14:00:00Z,2026-12-18T13:55:00Z,2026-12-18T14:00:00Z,5,HISTORICAL,CSV Fixture,2026-12-18T14:05:00Z,\n",
        encoding="utf-8",
    )
    loaded = load_csv_updates(csv_file)
    assert len(loaded) == 1
    assert loaded[0].source_type == SourceType.HISTORICAL

    bza_cfg = get_station_transfer_config("BZA")
    assert bza_cfg.transfer_source == TransferSource.STATION_CONFIG
    assert bza_cfg.minimum_transfer_minutes == 20

    vskp_cfg = get_station_transfer_config("VSKP", user_fallback_minutes=25)
    assert vskp_cfg.transfer_source == TransferSource.USER_CONFIGURED
    assert vskp_cfg.confidence == "USER_FALLBACK"

    resp = get_train_updates("12728", retrieved_at=datetime(2026, 12, 18, 14, 15, tzinfo=timezone.utc))
    assert resp.train_id == "12728"
    assert resp.freshness_status == FreshnessStatus.FRESH
    assert len(resp.updates) == 1
