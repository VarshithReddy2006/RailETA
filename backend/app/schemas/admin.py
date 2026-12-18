"""Admin Operations Control Center schemas (fleet telemetry, weather broadcast, custom trains)."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .common import FrozenSchemaModel, UtcDatetime
from .enums import RiskBand, ScenarioPresetId
from .journey import ExplanationDriver, StationPropagation

HHMM_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
STATION_CODE_PATTERN = r"^[A-Z0-9]{1,16}$"
TRAIN_ID_PATTERN = r"^[A-Z0-9_-]{1,32}$"


class PaceStatus(str, Enum):
    """Operational train pace classification shown on the Admin fleet map and table."""

    FAST = "FAST"
    NORMAL = "NORMAL"
    SLOW = "SLOW"
    FOG_CRAWL = "FOG_CRAWL"


class AdminWeatherConfig(FrozenSchemaModel):
    """Active corridor weather & simulation broadcast stored in DynamoDB."""

    preset_id: ScenarioPresetId = ScenarioPresetId.SEVERE_FOG
    initial_delay_minutes: int = Field(default=35, ge=0, le=1440)
    disruption_factor: float = Field(default=1.5, ge=0.5, le=5.0)
    simulate_stale: bool = False
    weather_summary: str = Field(
        default="Dense Fog · 14°C · 0.6 km vis",
        min_length=1,
        max_length=160,
    )
    visibility_km: float = Field(default=0.6, ge=0.05, le=50.0)
    temperature_c: float = Field(default=14.0, ge=-30.0, le=60.0)
    updated_at: UtcDatetime


class AdminWeatherUpdateRequest(FrozenSchemaModel):
    """Request payload for POST /v1/admin/weather."""

    preset_id: ScenarioPresetId = ScenarioPresetId.SEVERE_FOG
    initial_delay_minutes: int = Field(default=35, ge=0, le=1440)
    disruption_factor: float | None = Field(default=None, ge=0.5, le=5.0)
    simulate_stale: bool = False
    weather_summary: str | None = Field(default=None, max_length=160)
    visibility_km: float | None = Field(default=None, ge=0.05, le=50.0)
    temperature_c: float | None = Field(default=None, ge=-30.0, le=60.0)

    @model_validator(mode="after")
    def _check_visibility_consistent_with_preset(self) -> "AdminWeatherUpdateRequest":
        if self.visibility_km is None:
            return self
        if self.preset_id == ScenarioPresetId.CLEAR and self.visibility_km < 3.0:
            raise ValueError("CLEAR weather preset requires visibility_km >= 3.0.")
        if self.preset_id == ScenarioPresetId.WINTER_FOG and self.visibility_km > 4.0:
            raise ValueError("WINTER_FOG preset requires visibility_km <= 4.0.")
        if self.preset_id == ScenarioPresetId.SEVERE_FOG and self.visibility_km > 2.0:
            raise ValueError("SEVERE_FOG preset requires visibility_km <= 2.0.")
        return self


class FleetStopInput(FrozenSchemaModel):
    """Optional station stop supplied when adding a new train from the frontend modal."""

    station_code: str = Field(..., min_length=1, max_length=16, pattern=STATION_CODE_PATTERN)
    station_name: str = Field(..., min_length=1, max_length=120)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    scheduled_arrival_hhmm: str | None = Field(default=None, pattern=HHMM_PATTERN)
    scheduled_departure_hhmm: str | None = Field(default=None, pattern=HHMM_PATTERN)
    day_offset: int = Field(default=0, ge=0, le=7)
    dwell_minutes: int = Field(default=2, ge=0, le=120)
    is_fog_corridor: bool = False

    @field_validator("station_code", mode="before")
    @classmethod
    def _upper_station_code(cls, value: str) -> str:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("station_name", mode="before")
    @classmethod
    def _clean_station_name(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


class FleetTrainCreateRequest(FrozenSchemaModel):
    """Request payload for POST /v1/admin/fleet/trains."""

    train_id: str = Field(..., min_length=1, max_length=32, pattern=TRAIN_ID_PATTERN)
    train_name: str = Field(..., min_length=1, max_length=120)
    origin_station: str = Field(..., min_length=1, max_length=16, pattern=STATION_CODE_PATTERN)
    destination_station: str = Field(..., min_length=1, max_length=16, pattern=STATION_CODE_PATTERN)
    scheduled_speed_kmh: int = Field(default=62, ge=20, le=200)
    initial_delay_minutes: int = Field(default=15, ge=0, le=1440)
    starting_progress_pct: float = Field(default=25.0, ge=0.0, le=98.0)
    connection_cutoff_hhmm: str | None = Field(default=None, pattern=HHMM_PATTERN)
    min_transfer_minutes: int = Field(default=25, ge=0, le=360)
    overwrite: bool = False
    stops: list[FleetStopInput] = Field(default_factory=list)

    @field_validator("train_id", "origin_station", "destination_station", mode="before")
    @classmethod
    def _upper_identifiers(cls, value: str) -> str:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("train_name", mode="before")
    @classmethod
    def _clean_train_name(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_route_and_stops(self) -> "FleetTrainCreateRequest":
        if self.origin_station == self.destination_station:
            raise ValueError("origin_station and destination_station must be different.")

        if self.stops:
            if len(self.stops) < 2:
                raise ValueError("stops must contain at least 2 stations when provided.")
            prev_key: tuple[int, int] | None = None
            prev_code: str | None = None
            for stop in self.stops:
                if prev_code is not None and stop.station_code == prev_code:
                    raise ValueError(f"Duplicate consecutive stop {stop.station_code}.")
                prev_code = stop.station_code

                hhmm = stop.scheduled_arrival_hhmm or stop.scheduled_departure_hhmm
                if hhmm is not None:
                    hh, mm = (int(x) for x in hhmm.split(":"))
                    cur_key = (stop.day_offset, hh * 60 + mm)
                    if prev_key is not None and cur_key < prev_key:
                        raise ValueError(
                            f"Stop {stop.station_code} schedule must be in ascending order."
                        )
                    prev_key = cur_key
                elif prev_key is not None and stop.day_offset < prev_key[0]:
                    raise ValueError(
                        f"Stop {stop.station_code} day_offset must be non-decreasing."
                    )
        return self


class FleetTrainStatus(FrozenSchemaModel):
    """Live simulated telemetry + ETA forecast for one train in the Admin fleet."""

    train_id: str
    train_name: str
    train_type: str = "Exp"
    origin_station: str
    destination_station: str
    route_label: str
    current_lat: float
    current_lng: float
    current_station_code: str
    current_station_name: str
    next_station_code: str
    next_station_name: str
    current_segment: str
    progress_pct: float = Field(..., ge=0.0, le=100.0)
    speed_kmh: int = Field(..., ge=5, le=200)
    scheduled_speed_kmh: int = Field(..., ge=10, le=200)
    speed_delta_pct: int
    pace_status: PaceStatus
    delay_minutes_p50: int
    scheduled_arrival: UtcDatetime
    eta_p10: UtcDatetime
    eta_p50: UtcDatetime
    eta_p90: UtcDatetime
    risk_band: RiskBand
    connection_is_demo: bool = False
    is_in_fog_zone: bool
    is_custom: bool = False
    drivers: list[ExplanationDriver] = Field(default_factory=list)
    sections: list[StationPropagation] = Field(default_factory=list)


class AdminFleetSummary(FrozenSchemaModel):
    """Top KPI strip aggregates for the Admin Operations Control Center."""

    total_trains: int
    moving_slow_count: int
    threatened_connections_count: int


class AdminFleetResponse(FrozenSchemaModel):
    """Response payload for GET /v1/admin/fleet and POST /v1/admin/weather."""

    status: Literal["OK"] = "OK"
    source_type: Literal["SIMULATED"] = "SIMULATED"
    generated_at: UtcDatetime
    weather: AdminWeatherConfig
    summary: AdminFleetSummary
    trains: list[FleetTrainStatus]
