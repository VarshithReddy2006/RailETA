"""Unit tests for Phase 4B (T4.1): alert threshold evaluation and non-PII formatting."""

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from app.schemas import (
    AlertThreshold,
    ArrivalQuantiles,
    FreshnessStatus,
    JourneyPlanResponse,
    RiskBand,
    SourceProvenance,
    SourceType,
    TransferSource,
)
from app.services.alert_logic import (
    ALERT_DISCLAIMER,
    SNS_SUBJECT_MAX_LENGTH,
    AlertLogicError,
    evaluate_and_format_alert,
    format_alert_message,
    should_trigger_alert,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLES_PATH = REPO_ROOT / "contracts" / "openapi_examples.json"


def test_threshold_evaluation_without_previous_band() -> None:
    assert should_trigger_alert(None, AlertThreshold.AT_RISK)[0] is False
    assert should_trigger_alert(RiskBand.DEPARTED, AlertThreshold.AT_RISK)[0] is False
    assert should_trigger_alert(RiskBand.SAFE, AlertThreshold.AT_RISK)[0] is False
    assert should_trigger_alert(RiskBand.AT_RISK, AlertThreshold.AT_RISK)[0] is True
    assert should_trigger_alert(RiskBand.HIGH_RISK, AlertThreshold.AT_RISK)[0] is True

    assert should_trigger_alert(RiskBand.SAFE, AlertThreshold.HIGH_RISK)[0] is False
    assert should_trigger_alert(RiskBand.AT_RISK, AlertThreshold.HIGH_RISK)[0] is False
    assert should_trigger_alert(RiskBand.HIGH_RISK, AlertThreshold.HIGH_RISK)[0] is True


def test_transition_suppression_only_triggers_on_escalation() -> None:
    # New entry / escalation triggers
    assert should_trigger_alert(RiskBand.AT_RISK, AlertThreshold.AT_RISK, RiskBand.SAFE)[0] is True
    assert should_trigger_alert(RiskBand.HIGH_RISK, AlertThreshold.AT_RISK, RiskBand.AT_RISK)[0] is True
    assert should_trigger_alert(RiskBand.HIGH_RISK, AlertThreshold.HIGH_RISK, RiskBand.AT_RISK)[0] is True

    # Unchanged or improved bands are suppressed
    assert should_trigger_alert(RiskBand.AT_RISK, AlertThreshold.AT_RISK, RiskBand.AT_RISK)[0] is False
    assert should_trigger_alert(RiskBand.HIGH_RISK, AlertThreshold.HIGH_RISK, RiskBand.HIGH_RISK)[0] is False
    assert should_trigger_alert(RiskBand.AT_RISK, AlertThreshold.AT_RISK, RiskBand.HIGH_RISK)[0] is False
    assert should_trigger_alert(RiskBand.SAFE, AlertThreshold.AT_RISK, RiskBand.HIGH_RISK)[0] is False


def test_format_alert_message_includes_provenance_and_has_no_pii_or_probabilities() -> None:
    arrival = ArrivalQuantiles(
        scheduled_at=datetime(2026, 12, 19, 0, 20, tzinfo=timezone.utc),
        p10=datetime(2026, 12, 19, 0, 45, tzinfo=timezone.utc),
        p50=datetime(2026, 12, 19, 1, 5, tzinfo=timezone.utc),
        p90=datetime(2026, 12, 19, 1, 30, tzinfo=timezone.utc),
    )
    live_source = SourceProvenance(
        type=SourceType.LIVE,
        name="Approved Feed",
        observed_at=datetime(2026, 12, 18, 22, 10, tzinfo=timezone.utc),
        retrieved_at=datetime(2026, 12, 18, 22, 12, tzinfo=timezone.utc),
        freshness=FreshnessStatus.FRESH,
        age_minutes=2.0,
    )

    subject, body = format_alert_message(
        journey_id="jr_" + "x" * 90,  # forces subject truncation check
        train_id="12728",
        risk_band=RiskBand.HIGH_RISK,
        previous_risk_band=RiskBand.AT_RISK,
        arrival=arrival,
        source=live_source,
        minimum_transfer_minutes=25,
        transfer_source=TransferSource.USER_CONFIGURED,
        connection_departure_at=datetime(2026, 12, 19, 1, 20, tzinfo=timezone.utc),
    )

    assert len(subject) <= SNS_SUBJECT_MAX_LENGTH
    assert "[LIVE]" in subject
    assert "AT_RISK -> HIGH_RISK" in body
    assert "P10 2026-12-19T00:45:00Z" in body
    assert "P50 2026-12-19T01:05:00Z" in body
    assert "P90 2026-12-19T01:30:00Z" in body
    assert "Observed At (UTC): 2026-12-18T22:10:00Z" in body
    assert "25 min (USER_CONFIGURED)" in body
    assert ALERT_DISCLAIMER in body
    assert "@" not in body
    assert "%" not in body
    assert "chance" not in body.lower()

    with pytest.raises(AlertLogicError):
        format_alert_message(
            journey_id=" ",
            train_id="12728",
            risk_band=RiskBand.AT_RISK,
            arrival=arrival,
            source=live_source,
        )


def test_evaluate_and_format_alert_with_openapi_example() -> None:
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    journey = JourneyPlanResponse.model_validate(examples["journey_plan_response_at_risk"])

    notif = evaluate_and_format_alert(journey, AlertThreshold.AT_RISK)
    assert notif.should_send is True
    assert notif.source_type == SourceType.SIMULATED
    assert notif.observed_at is None
    assert notif.subject is not None and "[SIMULATED]" in notif.subject
    assert notif.body is not None and "N/A (no live observation)" in notif.body

    suppressed = evaluate_and_format_alert(journey, AlertThreshold.HIGH_RISK)
    assert suppressed.should_send is False
    assert suppressed.subject is None
    assert suppressed.body is None

    no_conn = journey.model_copy(update={"connection": None})
    no_conn_notif = evaluate_and_format_alert(no_conn, AlertThreshold.AT_RISK)
    assert no_conn_notif.should_send is False
