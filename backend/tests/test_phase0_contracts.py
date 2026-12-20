"""Phase 0 (D2) contract validation tests for frozen schemas and OpenAPI examples."""

from datetime import timezone
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas import (
    AlertSubscriptionRequest,
    AlertSubscriptionResponse,
    ArrivalQuantiles,
    CanonicalUpdate,
    ErrorEnvelope,
    FreshnessStatus,
    HealthResponse,
    JourneyPlanRequest,
    JourneyPlanResponse,
    PredictionMethod,
    RiskBand,
    ScenarioPresetId,
    SimulateRequest,
    SourceType,
    StationPropagation,
    TrainUpdatesResponse,
    TransferConfigResponse,
    TransferSource,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_PATH = REPO_ROOT / "contracts" / "openapi_examples.json"


@pytest.fixture(scope="module")
def examples() -> dict:
    return json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))


def test_openapi_examples_validate_against_frozen_schemas(examples: dict) -> None:
    HealthResponse.model_validate(examples["health_response"])
    CanonicalUpdate.model_validate(examples["canonical_update_live_fresh"])
    CanonicalUpdate.model_validate(examples["canonical_update_stale"])
    JourneyPlanRequest.model_validate(examples["journey_plan_request_at_risk"])
    JourneyPlanResponse.model_validate(examples["journey_plan_response_at_risk"])
    SimulateRequest.model_validate(examples["simulate_request"])
    AlertSubscriptionRequest.model_validate(examples["alert_subscription_request"])
    AlertSubscriptionResponse.model_validate(examples["alert_subscription_response"])
    TrainUpdatesResponse.model_validate(examples["train_updates_response"])
    TransferConfigResponse.model_validate(examples["transfer_config_response_fallback"])
    ErrorEnvelope.model_validate(examples["error_envelope"])


def test_naive_timestamp_is_rejected_and_offset_normalizes_to_utc() -> None:
    with pytest.raises(ValidationError):
        CanonicalUpdate.model_validate(
            {
                "train_id": "12728",
                "station_code": "HYB",
                "observed_at": "2026-12-18T18:10:00",  # missing timezone offset
                "delay_minutes": 10,
                "source_type": "LIVE",
                "source_name": "Feed",
                "retrieved_at": "2026-12-18T18:12:00Z",
                "quality_flags": [],
            }
        )

    valid = CanonicalUpdate.model_validate(
        {
            "train_id": " 12728 ",
            "station_code": " hyb ",
            "observed_at": "2026-12-18T18:10:00+05:30",
            "delay_minutes": 10,
            "source_type": "LIVE",
            "source_name": "Feed",
            "retrieved_at": "2026-12-18T18:12:00+05:30",
            "quality_flags": [],
        }
    )
    assert valid.train_id == "12728"
    assert valid.station_code == "HYB"
    assert valid.observed_at.tzinfo == timezone.utc
    assert valid.observed_at.hour == 12
    assert valid.observed_at.minute == 40


def test_arrival_and_station_quantiles_enforce_monotonic_ordering() -> None:
    with pytest.raises(ValidationError):
        ArrivalQuantiles.model_validate(
            {
                "scheduled_at": "2026-12-18T18:00:00Z",
                "p10": "2026-12-18T18:20:00Z",
                "p50": "2026-12-18T18:10:00Z",  # p50 < p10 invalid
                "p90": "2026-12-18T18:30:00Z",
            }
        )

    with pytest.raises(ValidationError):
        StationPropagation.model_validate(
            {
                "station_code": "BZA",
                "station_name": "Vijayawada",
                "scheduled_arrival": "2026-12-18T15:00:00Z",
                "predicted_p10": "2026-12-18T15:10:00Z",
                "predicted_p50": "2026-12-18T15:40:00Z",
                "predicted_p90": "2026-12-18T15:30:00Z",  # p90 < p50 invalid
                "dwell_minutes": 10,
                "delay_minutes_p50": 40,
            }
        )


def test_journey_plan_request_rejects_same_origin_and_destination_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        JourneyPlanRequest.model_validate(
            {
                "train_id": "12728",
                "origin_station": "hyb",
                "destination_station": "HYB",
                "journey_date": "2026-12-18",
            }
        )

    with pytest.raises(ValidationError):
        JourneyPlanRequest.model_validate(
            {
                "train_id": "12728",
                "origin_station": "HYB",
                "destination_station": "VSKP",
                "journey_date": "2026-12-18",
                "unexpected_field": "nope",
            }
        )


def test_frozen_enums_match_frontend_contract() -> None:
    assert {e.value for e in SourceType} == {"LIVE", "CROWDSOURCED", "HISTORICAL", "SIMULATED"}
    assert {e.value for e in FreshnessStatus} == {
        "FRESH",
        "STALE",
        "UNAVAILABLE",
        "NOT_APPLICABLE",
    }
    assert {e.value for e in RiskBand} == {"SAFE", "AT_RISK", "HIGH_RISK", "DEPARTED"}
    assert {e.value for e in PredictionMethod} == {"BASELINE", "LIGHTGBM_QUANTILE"}
    assert {e.value for e in TransferSource} == {"STATION_CONFIG", "USER_CONFIGURED"}
    assert {e.value for e in ScenarioPresetId} == {
        "clear",
        "moderate_delay",
        "winter_fog",
        "severe_fog",
    }
