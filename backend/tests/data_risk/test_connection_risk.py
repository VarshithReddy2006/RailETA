"""Unit tests for Phase 1E (T1-B): connection risk bands and exact boundary conditions."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas import ArrivalQuantiles, RiskBand, TransferSource
from app.services.connection_risk import (
    DEFAULT_MINIMUM_TRANSFER_MINUTES,
    ConnectionRiskError,
    evaluate_connection_risk,
)


def _quantiles() -> ArrivalQuantiles:
    # Base arrival window: P10=00:05Z, P50=00:15Z, P90=00:35Z
    return ArrivalQuantiles(
        scheduled_at=datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc),
        p10=datetime(2026, 12, 19, 0, 5, tzinfo=timezone.utc),
        p50=datetime(2026, 12, 19, 0, 15, tzinfo=timezone.utc),
        p90=datetime(2026, 12, 19, 0, 35, tzinfo=timezone.utc),
    )


def test_departed_takes_precedence_at_equality_and_past() -> None:
    arrival = _quantiles()
    dep = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)  # well after P90+M

    at_equal = evaluate_connection_risk(arrival, dep, 25, TransferSource.USER_CONFIGURED, now=dep)
    assert at_equal.risk_band == RiskBand.DEPARTED

    in_past = evaluate_connection_risk(
        arrival, dep, 25, TransferSource.USER_CONFIGURED, now=dep + timedelta(seconds=1)
    )
    assert in_past.risk_band == RiskBand.DEPARTED


def test_safe_at_risk_high_risk_exact_boundaries() -> None:
    arrival = _quantiles()
    now = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)
    m = 25
    # P50 + M = 00:40Z; P90 + M = 01:00Z

    # Exact equality P90 + M == D -> SAFE (buffer_p90_minutes == 0)
    safe_exact = evaluate_connection_risk(
        arrival,
        datetime(2026, 12, 19, 1, 0, 0, tzinfo=timezone.utc),
        m,
        TransferSource.USER_CONFIGURED,
        now=now,
    )
    assert safe_exact.risk_band == RiskBand.SAFE
    assert safe_exact.buffer_p90_minutes == 0
    assert safe_exact.buffer_p50_minutes == 20

    # 1 second before P90 + M -> AT_RISK (buffer_p90_minutes == -1)
    at_risk_upper = evaluate_connection_risk(
        arrival,
        datetime(2026, 12, 19, 0, 59, 59, tzinfo=timezone.utc),
        m,
        TransferSource.USER_CONFIGURED,
        now=now,
    )
    assert at_risk_upper.risk_band == RiskBand.AT_RISK
    assert at_risk_upper.buffer_p90_minutes == -1

    # Exact equality P50 + M == D -> AT_RISK (buffer_p50_minutes == 0)
    at_risk_lower = evaluate_connection_risk(
        arrival,
        datetime(2026, 12, 19, 0, 40, 0, tzinfo=timezone.utc),
        m,
        TransferSource.USER_CONFIGURED,
        now=now,
    )
    assert at_risk_lower.risk_band == RiskBand.AT_RISK
    assert at_risk_lower.buffer_p50_minutes == 0

    # 1 second before P50 + M -> HIGH_RISK (buffer_p50_minutes == -1)
    high_risk_exact = evaluate_connection_risk(
        arrival,
        datetime(2026, 12, 19, 0, 39, 59, tzinfo=timezone.utc),
        m,
        TransferSource.USER_CONFIGURED,
        now=now,
    )
    assert high_risk_exact.risk_band == RiskBand.HIGH_RISK
    assert high_risk_exact.buffer_p50_minutes == -1


def test_missing_transfer_time_enforces_user_configured_fallback() -> None:
    arrival = _quantiles()
    now = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)
    dep = datetime(2026, 12, 19, 1, 10, tzinfo=timezone.utc)

    # Even if STATION_CONFIG was passed, missing M forces USER_CONFIGURED fallback
    assessed = evaluate_connection_risk(
        arrival,
        dep,
        minimum_transfer_minutes=None,
        transfer_source=TransferSource.STATION_CONFIG,
        now=now,
    )
    assert assessed.minimum_transfer_minutes == DEFAULT_MINIMUM_TRANSFER_MINUTES
    assert assessed.transfer_source == TransferSource.USER_CONFIGURED
    assert assessed.risk_band == RiskBand.SAFE
    assert "%" not in assessed.reason
    assert "chance" not in assessed.reason.lower()


def test_rejects_naive_datetimes_and_inverted_quantiles() -> None:
    arrival = _quantiles()
    with pytest.raises(ConnectionRiskError):
        evaluate_connection_risk(
            arrival,
            datetime(2026, 12, 19, 1, 0),  # naive
            25,
            now=datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc),
        )

    with pytest.raises(ValidationError):
        ArrivalQuantiles(
            scheduled_at=datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc),
            p10=datetime(2026, 12, 19, 0, 30, tzinfo=timezone.utc),
            p50=datetime(2026, 12, 19, 0, 15, tzinfo=timezone.utc),
            p90=datetime(2026, 12, 19, 0, 35, tzinfo=timezone.utc),
        )
