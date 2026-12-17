"""Alert subscription request and response schemas (FR-10)."""

from pydantic import Field, field_validator

from .common import FrozenSchemaModel
from .enums import AlertChannel, AlertStatus, AlertThreshold


class AlertSubscriptionRequest(FrozenSchemaModel):
    """Request payload for POST /v1/journeys/{journey_id}/alerts."""

    destination: str = Field(..., min_length=3, max_length=254)
    channel: AlertChannel = AlertChannel.EMAIL
    threshold: AlertThreshold = AlertThreshold.AT_RISK

    @field_validator("destination", mode="before")
    @classmethod
    def _validate_destination(cls, value: str) -> str:
        if isinstance(value, str):
            cleaned = value.strip()
            if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
                raise ValueError("EMAIL destination must be a valid email address.")
            return cleaned
        return value


class AlertSubscriptionResponse(FrozenSchemaModel):
    """Response payload for POST /v1/journeys/{journey_id}/alerts."""

    alert_id: str = Field(..., min_length=1, max_length=64)
    journey_id: str = Field(..., min_length=1, max_length=64)
    status: AlertStatus
    destination: str = Field(..., min_length=3, max_length=254)
    channel: AlertChannel
    threshold: AlertThreshold
    notice: str = Field(..., min_length=1)
