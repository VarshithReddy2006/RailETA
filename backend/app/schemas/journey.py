"""Journey planning, prediction, propagation, and connection-risk schemas."""

from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .common import (
    FrozenSchemaModel,
    UtcDatetime,
    normalize_station_code,
    normalize_train_id,
)
from .enums import PredictionMethod, RiskBand, ScenarioPresetId, TransferSource
from .update import SourceProvenance


class ConnectionInput(FrozenSchemaModel):
    """Optional connecting train details supplied by the passenger."""

    departure_at: UtcDatetime
    minimum_transfer_minutes: int = Field(..., ge=0, le=360)
    transfer_source: TransferSource = TransferSource.USER_CONFIGURED


class ScenarioInput(FrozenSchemaModel):
    """Optional scenario parameters for demo simulation or live mode selection."""

    mode: Literal["SIMULATED", "LIVE"] = "SIMULATED"
    preset_id: ScenarioPresetId | None = None
    initial_delay_minutes: int = Field(default=0, ge=0, le=1440)
    disruption_factor: float | None = Field(default=None, ge=0.5, le=5.0)
    simulate_stale: bool = False


class JourneyPlanRequest(FrozenSchemaModel):
    """Request payload for POST /v1/journeys/plan."""

    train_id: str = Field(..., min_length=1, max_length=32)
    origin_station: str = Field(..., min_length=1, max_length=16)
    destination_station: str = Field(..., min_length=1, max_length=16)
    journey_date: date
    connection: ConnectionInput | None = None
    scenario: ScenarioInput | None = None
    apply_corridor_weather: bool = False

    @field_validator("train_id", mode="before")
    @classmethod
    def _clean_train_id(cls, value: str) -> str:
        return normalize_train_id(value)

    @field_validator("origin_station", "destination_station", mode="before")
    @classmethod
    def _clean_station_code(cls, value: str) -> str:
        return normalize_station_code(value)

    @model_validator(mode="after")
    def _check_distinct_stations(self) -> "JourneyPlanRequest":
        if self.origin_station == self.destination_station:
            raise ValueError("origin_station and destination_station must be different.")
        return self


class SimulateRequest(FrozenSchemaModel):
    """Request payload for POST /v1/journeys/{journey_id}/simulate."""

    preset_id: ScenarioPresetId | None = None
    delay_minutes: int = Field(..., ge=0, le=1440)
    disruption_factor: float | None = Field(default=None, ge=0.5, le=5.0)
    simulate_stale: bool = False
    persist: bool = True


class ArrivalQuantiles(FrozenSchemaModel):
    """Destination arrival quantile window with monotonic ordering invariant."""

    scheduled_at: UtcDatetime
    p10: UtcDatetime
    p50: UtcDatetime
    p90: UtcDatetime

    @model_validator(mode="after")
    def _check_monotonic_quantiles(self) -> "ArrivalQuantiles":
        if not (self.p10 <= self.p50 <= self.p90):
            raise ValueError("Arrival quantiles must satisfy p10 <= p50 <= p90.")
        return self


class StationPropagation(FrozenSchemaModel):
    """Per-station downstream arrival forecast along the remaining route."""

    station_code: str = Field(..., min_length=1, max_length=16)
    station_name: str = Field(..., min_length=1, max_length=120)
    scheduled_arrival: UtcDatetime
    predicted_p10: UtcDatetime
    predicted_p50: UtcDatetime
    predicted_p90: UtcDatetime
    dwell_minutes: int = Field(..., ge=0, le=360)
    delay_minutes_p50: int = Field(..., ge=-180, le=2880)
    is_disrupted: bool | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    is_major_stop: bool | None = None
    crossing_time_ist: str | None = Field(default=None, max_length=16)
    visibility_km: float | None = Field(default=None, ge=0.0, le=50.0)
    temperature_c: float | None = None
    humidity_pct: int | None = Field(default=None, ge=0, le=100)
    fog_level: Literal["CLEAR", "MIST_RISK", "DENSE_FOG"] | None = None
    fog_label: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _check_station_quantiles(self) -> "StationPropagation":
        if not (self.predicted_p10 <= self.predicted_p50 <= self.predicted_p90):
            raise ValueError(
                f"Station {self.station_code} quantiles must satisfy predicted_p10 <= predicted_p50 <= predicted_p90."
            )
        return self


class ConnectionAssessment(FrozenSchemaModel):
    """Evaluated connection risk band and transfer buffer metrics."""

    risk_band: RiskBand
    departure_at: UtcDatetime
    minimum_transfer_minutes: int = Field(..., ge=0, le=360)
    transfer_source: TransferSource
    buffer_p50_minutes: int
    buffer_p90_minutes: int
    reason: str = Field(..., min_length=1)


class AlternativeService(FrozenSchemaModel):
    """Feasible later connecting train from a verified timetable fixture."""

    train_id: str = Field(..., min_length=1, max_length=32)
    train_name: str = Field(..., min_length=1, max_length=120)
    departure_at: UtcDatetime
    buffer_after_p90_minutes: int
    source_name: str = Field(..., min_length=1, max_length=120)
    retrieved_at: UtcDatetime


class ExplanationDriver(FrozenSchemaModel):
    """Human-readable factor explaining the predicted ETA and risk."""

    factor: str = Field(..., min_length=1, max_length=120)
    impact_label: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1)


class JourneyPlanResponse(FrozenSchemaModel):
    """Canonical response payload for /v1/journeys/plan, GET /v1/journeys/{id}, and /simulate."""

    journey_id: str = Field(..., min_length=1, max_length=64)
    train_id: str = Field(..., min_length=1, max_length=64)
    origin_station: str = Field(..., min_length=1, max_length=16)
    destination_station: str = Field(..., min_length=1, max_length=16)
    journey_date: date
    status: Literal["PREDICTED"] = "PREDICTED"
    source: SourceProvenance
    arrival: ArrivalQuantiles
    sections: list[StationPropagation] = Field(default_factory=list)
    connection: ConnectionAssessment | None = None
    alternatives: list[AlternativeService] = Field(default_factory=list)
    drivers: list[ExplanationDriver] = Field(default_factory=list)
    method: PredictionMethod
    model_version: str = Field(..., min_length=1, max_length=64)
    scenario_source: Literal["DEFAULT", "ADMIN_BROADCAST", "GEO_WEATHER", "USER"] = "DEFAULT"
    warnings: list[str] = Field(default_factory=list)
