"""Admin Operations Control Center schemas (fleet telemetry, weather broadcast, custom trains)."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import Field

from .common import FrozenSchemaModel, UtcDatetime
from .enums import RiskBand, ScenarioPresetId
from .journey import ExplanationDriver, StationPropagation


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


class FleetStopInput(FrozenSchemaModel):
    """Optional station stop supplied when adding a new train from the frontend modal."""

    station_code: str = Field(..., min_length=1, max_length=16)
    station_name: str = Field(..., min_length=1, max_length=120)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    scheduled_arrival_hhmm: str | None = None
    scheduled_departure_hhmm: str | None = None
    day_offset: int = Field(default=0, ge=0, le=7)
    dwell_minutes: int = Field(default=2, ge=0, le=120)
    is_fog_corridor: bool = False


class FleetTrainCreateRequest(FrozenSchemaModel):
    """Request payload for POST /v1/admin/fleet/trains."""

    train_id: str = Field(..., min_length=1, max_length=32)
    train_name: str = Field(..., min_length=1, max_length=120)
    origin_station: str = Field(..., min_length=1, max_length=16)
    destination_station: str = Field(..., min_length=1, max_length=16)
    scheduled_speed_kmh: int = Field(default=62, ge=20, le=200)
    initial_delay_minutes: int = Field(default=15, ge=0, le=1440)
    starting_progress_pct: float = Field(default=25.0, ge=0.0, le=98.0)
    connection_cutoff_hhmm: str | None = None
    min_transfer_minutes: int = Field(default=25, ge=0, le=360)
    stops: list[FleetStopInput] = Field(default_factory=list)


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
