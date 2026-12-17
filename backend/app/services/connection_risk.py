"""Pure connection-risk assessment engine implementing PRD Sec 8 / TRD Sec 7 (Owner: Trishank)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math

from app.schemas import (
    ArrivalQuantiles,
    ConnectionAssessment,
    RiskBand,
    TransferSource,
)

DEFAULT_MINIMUM_TRANSFER_MINUTES = 25


class ConnectionRiskError(ValueError):
    """Raised when connection risk inputs violate required invariants."""


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ConnectionRiskError(f"{field_name} must be timezone-aware (ISO-8601 with offset).")
    return dt.astimezone(timezone.utc)


def evaluate_connection_risk(
    arrival: ArrivalQuantiles,
    departure_at: datetime,
    minimum_transfer_minutes: int | None = None,
    transfer_source: TransferSource | None = None,
    *,
    now: datetime | None = None,
) -> ConnectionAssessment:
    """Evaluate connection feasibility from predicted arrival quantiles and transfer buffer.

    Rules (PRD Sec 8 / TRD Sec 7):
      - DEPARTED:  D <= now
      - SAFE:      P90 + M <= D
      - AT_RISK:   P50 + M <= D < P90 + M
      - HIGH_RISK: P50 + M > D

    When minimum_transfer_minutes is unavailable (None), falls back to
    DEFAULT_MINIMUM_TRANSFER_MINUTES and enforces transfer_source = USER_CONFIGURED.
    """
    if not isinstance(arrival, ArrivalQuantiles):
        arrival = ArrivalQuantiles.model_validate(arrival)

    dep_utc = _ensure_utc(departure_at, "departure_at")
    now_utc = _ensure_utc(now, "now") if now is not None else datetime.now(timezone.utc)

    if minimum_transfer_minutes is None:
        effective_m = DEFAULT_MINIMUM_TRANSFER_MINUTES
        effective_source = TransferSource.USER_CONFIGURED
    else:
        if minimum_transfer_minutes < 0 or minimum_transfer_minutes > 360:
            raise ConnectionRiskError("minimum_transfer_minutes must be between 0 and 360.")
        effective_m = minimum_transfer_minutes
        effective_source = transfer_source or TransferSource.USER_CONFIGURED

    transfer_delta = timedelta(minutes=effective_m)
    p50_cutoff = arrival.p50.astimezone(timezone.utc) + transfer_delta
    p90_cutoff = arrival.p90.astimezone(timezone.utc) + transfer_delta

    buffer_p50_minutes = math.floor((dep_utc - p50_cutoff).total_seconds() / 60.0)
    buffer_p90_minutes = math.floor((dep_utc - p90_cutoff).total_seconds() / 60.0)

    if dep_utc <= now_utc:
        risk_band = RiskBand.DEPARTED
        reason = (
            "The connecting departure time has already passed; "
            "do not treat this connection as catchable."
        )
    elif p90_cutoff <= dep_utc:
        risk_band = RiskBand.SAFE
        reason = (
            f"Even the later P90 arrival estimate leaves a +{buffer_p90_minutes} min buffer "
            f"above the {effective_m} min transfer requirement."
        )
    elif p50_cutoff <= dep_utc:
        risk_band = RiskBand.AT_RISK
        reason = (
            f"The median (P50) estimate fits (+{buffer_p50_minutes} min buffer), "
            f"but the slower P90 tail falls {abs(buffer_p90_minutes)} min short of the "
            f"{effective_m} min transfer requirement."
        )
    else:
        risk_band = RiskBand.HIGH_RISK
        reason = (
            f"The median (P50) arrival leaves {buffer_p50_minutes} min margin and does not "
            f"satisfy the configured {effective_m} min transfer time."
        )

    return ConnectionAssessment(
        risk_band=risk_band,
        departure_at=dep_utc,
        minimum_transfer_minutes=effective_m,
        transfer_source=effective_source,
        buffer_p50_minutes=buffer_p50_minutes,
        buffer_p90_minutes=buffer_p90_minutes,
        reason=reason,
    )
