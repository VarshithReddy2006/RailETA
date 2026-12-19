"""Canonical train update, provenance, and station transfer schemas (TRD Sec 5.2 & 8)."""

from typing import Literal

from pydantic import Field, field_validator

from .common import (
    FrozenSchemaModel,
    UtcDatetime,
    normalize_station_code,
    normalize_train_id,
)
from .enums import FreshnessStatus, SourceType, TransferSource


class CanonicalUpdate(FrozenSchemaModel):
    """Normalized running update schema across LIVE, HISTORICAL, and SIMULATED adapters."""

    train_id: str = Field(..., min_length=1, max_length=32)
    station_code: str = Field(..., min_length=1, max_length=16)
    observed_at: UtcDatetime
    scheduled_arrival: UtcDatetime | None = None
    actual_or_reported_arrival: UtcDatetime | None = None
    delay_minutes: int = Field(..., ge=-180, le=2880)
    source_type: SourceType
    source_name: str = Field(..., min_length=1, max_length=120)
    retrieved_at: UtcDatetime
    quality_flags: list[str] = Field(default_factory=list)

    @field_validator("train_id", mode="before")
    @classmethod
    def _normalize_train_id(cls, value: str) -> str:
        return normalize_train_id(value)

    @field_validator("station_code", mode="before")
    @classmethod
    def _normalize_station_code(cls, value: str) -> str:
        return normalize_station_code(value)


class SourceProvenance(FrozenSchemaModel):
    """Response-level data provenance block consumed by the frontend ProvenanceBadge."""

    type: SourceType
    name: str = Field(..., min_length=1, max_length=120)
    observed_at: UtcDatetime | None = None
    retrieved_at: UtcDatetime
    freshness: FreshnessStatus
    age_minutes: float | None = Field(default=None, ge=0.0)


class TrainUpdatesResponse(FrozenSchemaModel):
    """Response for GET /v1/trains/{train_id}/updates."""

    train_id: str = Field(..., min_length=1, max_length=32)
    source_type: SourceType
    source_name: str = Field(..., min_length=1, max_length=120)
    freshness_status: FreshnessStatus
    retrieved_at: UtcDatetime
    updates: list[CanonicalUpdate] = Field(default_factory=list)


class TransferConfigResponse(FrozenSchemaModel):
    """Response for GET /v1/stations/{station_code}/transfer-config."""

    station_code: str = Field(..., min_length=1, max_length=16)
    minimum_transfer_minutes: int = Field(..., ge=0, le=360)
    transfer_source: TransferSource
    confidence: Literal["HIGH", "MEDIUM", "USER_FALLBACK"]
    note: str = Field(..., min_length=1)
