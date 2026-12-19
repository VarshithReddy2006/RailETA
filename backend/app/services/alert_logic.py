"""Pure alert threshold evaluation and non-PII notification formatting (Owner: Trishank, Phase 4B / T4.1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.schemas import (
    AlertThreshold,
    ArrivalQuantiles,
    JourneyPlanResponse,
    RiskBand,
    SourceProvenance,
    SourceType,
    TransferSource,
)

SNS_SUBJECT_MAX_LENGTH = 100
ALERT_DISCLAIMER = (
    "Notice: Alerts depend on update availability and are decision-support only. "
    "Always verify with official railway sources and station staff."
)

_BAND_SEVERITY: dict[RiskBand, int] = {
    RiskBand.SAFE: 0,
    RiskBand.AT_RISK: 1,
    RiskBand.HIGH_RISK: 2,
}


class AlertLogicError(ValueError):
    """Raised when alert evaluation or formatting inputs are invalid."""


@dataclass(frozen=True)
class AlertNotification:
    """Evaluated alert decision and non-PII SNS message payload."""

    should_send: bool
    reason: str
    journey_id: str
    train_id: str
    threshold: AlertThreshold
    risk_band: RiskBand | None
    previous_risk_band: RiskBand | None
    source_type: SourceType
    observed_at: datetime | None
    subject: str | None
    body: str | None


def _meets_threshold(band: RiskBand, threshold: AlertThreshold) -> bool:
    """Return True if a catchable connection risk band meets or exceeds the threshold."""
    if band not in _BAND_SEVERITY:
        # DEPARTED connections are already past departure and do not emit catch-risk alerts.
        return False
    required = RiskBand.AT_RISK if threshold == AlertThreshold.AT_RISK else RiskBand.HIGH_RISK
    return _BAND_SEVERITY[band] >= _BAND_SEVERITY[required]


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def should_trigger_alert(
    current_risk_band: RiskBand | None,
    threshold: AlertThreshold = AlertThreshold.AT_RISK,
    previous_risk_band: RiskBand | None = None,
) -> tuple[bool, str]:
    """Evaluate whether a risk band (or transition) should emit an opt-in alert.

    Rules:
      - No connection (`None`) or `DEPARTED` never triggers a catch-risk alert.
      - `threshold=AT_RISK` triggers on `AT_RISK` and `HIGH_RISK`.
      - `threshold=HIGH_RISK` triggers on `HIGH_RISK` only.
      - When `previous_risk_band` is supplied, only trigger on new entry or escalation
        (`severity(current) > severity(previous)`) to avoid repeat or improvement noise.
    """
    if current_risk_band is None:
        return False, "No connecting train configured for this journey."

    if current_risk_band == RiskBand.DEPARTED:
        return False, "Connection has already departed; no catch-risk alert triggered."

    if not _meets_threshold(current_risk_band, threshold):
        return (
            False,
            f"Risk band {current_risk_band.value} is below alert threshold {threshold.value}.",
        )

    if previous_risk_band is None:
        return (
            True,
            f"Risk band {current_risk_band.value} meets alert threshold {threshold.value}.",
        )

    if previous_risk_band == current_risk_band:
        return (
            False,
            f"Risk band remained unchanged at {current_risk_band.value}; alert suppressed.",
        )

    prev_sev = _BAND_SEVERITY.get(previous_risk_band)
    curr_sev = _BAND_SEVERITY[current_risk_band]
    if prev_sev is not None and curr_sev < prev_sev:
        return (
            False,
            f"Risk improved from {previous_risk_band.value} to {current_risk_band.value}; alert suppressed.",
        )

    return (
        True,
        f"Risk escalated from {previous_risk_band.value} to {current_risk_band.value} "
        f"(threshold {threshold.value}).",
    )


def format_alert_message(
    *,
    journey_id: str,
    train_id: str,
    risk_band: RiskBand,
    arrival: ArrivalQuantiles,
    source: SourceProvenance,
    previous_risk_band: RiskBand | None = None,
    minimum_transfer_minutes: int | None = None,
    transfer_source: TransferSource | None = None,
    connection_departure_at: datetime | None = None,
) -> tuple[str, str]:
    """Build a concise, non-PII SNS subject and body containing full provenance context."""
    clean_journey = journey_id.strip()
    clean_train = train_id.strip().upper()
    if not clean_journey or not clean_train:
        raise AlertLogicError("journey_id and train_id must not be blank.")

    raw_subject = (
        f"RailETA [{source.type.value}] {clean_train}: "
        f"Connection {risk_band.value} ({clean_journey})"
    )
    subject = (
        raw_subject
        if len(raw_subject) <= SNS_SUBJECT_MAX_LENGTH
        else raw_subject[: SNS_SUBJECT_MAX_LENGTH - 3] + "..."
    )

    observed_label = (
        _format_utc(source.observed_at)
        if source.observed_at is not None
        else "N/A (no live observation)"
    )

    transition_line = (
        f"Risk Band: {previous_risk_band.value} -> {risk_band.value}"
        if previous_risk_band is not None and previous_risk_band != risk_band
        else f"Risk Band: {risk_band.value}"
    )

    lines = [
        f"RailETA Connection Risk Alert ({source.type.value})",
        f"Journey ID: {clean_journey}",
        f"Train ID: {clean_train}",
        transition_line,
        (
            "Predicted Arrival Window (UTC): "
            f"P10 {_format_utc(arrival.p10)} | "
            f"P50 {_format_utc(arrival.p50)} | "
            f"P90 {_format_utc(arrival.p90)}"
        ),
    ]

    if connection_departure_at is not None:
        if connection_departure_at.tzinfo is None or connection_departure_at.utcoffset() is None:
            raise AlertLogicError("connection_departure_at must be timezone-aware.")
        lines.append(f"Connection Departure (UTC): {_format_utc(connection_departure_at)}")

    if minimum_transfer_minutes is not None:
        src_label = (transfer_source or TransferSource.USER_CONFIGURED).value
        lines.append(f"Minimum Transfer Time: {minimum_transfer_minutes} min ({src_label})")

    lines.extend(
        [
            f"Data Source: {source.type.value} ({source.name})",
            f"Freshness: {source.freshness.value}",
            f"Observed At (UTC): {observed_label}",
            f"Retrieved At (UTC): {_format_utc(source.retrieved_at)}",
            "",
            ALERT_DISCLAIMER,
        ]
    )

    return subject, "\n".join(lines)


def evaluate_and_format_alert(
    journey: JourneyPlanResponse,
    threshold: AlertThreshold = AlertThreshold.AT_RISK,
    *,
    previous_risk_band: RiskBand | None = None,
) -> AlertNotification:
    """Evaluate a JourneyPlanResponse against threshold and format a non-PII SNS alert."""
    current_band = journey.connection.risk_band if journey.connection is not None else None
    should_send, reason = should_trigger_alert(
        current_band,
        threshold=threshold,
        previous_risk_band=previous_risk_band,
    )

    if not should_send or current_band is None:
        return AlertNotification(
            should_send=False,
            reason=reason,
            journey_id=journey.journey_id,
            train_id=journey.train_id,
            threshold=threshold,
            risk_band=current_band,
            previous_risk_band=previous_risk_band,
            source_type=journey.source.type,
            observed_at=journey.source.observed_at,
            subject=None,
            body=None,
        )

    assert journey.connection is not None
    subject, body = format_alert_message(
        journey_id=journey.journey_id,
        train_id=journey.train_id,
        risk_band=current_band,
        arrival=journey.arrival,
        source=journey.source,
        previous_risk_band=previous_risk_band,
        minimum_transfer_minutes=journey.connection.minimum_transfer_minutes,
        transfer_source=journey.connection.transfer_source,
        connection_departure_at=journey.connection.departure_at,
    )

    return AlertNotification(
        should_send=True,
        reason=reason,
        journey_id=journey.journey_id,
        train_id=journey.train_id,
        threshold=threshold,
        risk_band=current_band,
        previous_risk_band=previous_risk_band,
        source_type=journey.source.type,
        observed_at=journey.source.observed_at,
        subject=subject,
        body=body,
    )
