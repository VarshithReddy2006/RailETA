"""Schemas for 24h National Schedule, 25-Zone Geo-Weather, Congestion, and Check-ins."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field, model_validator

from .admin import PaceStatus
from .common import FrozenSchemaModel, UtcDatetime
from .enums import RiskBand, ScenarioPresetId


class HourlyScheduleBucket(FrozenSchemaModel):
    hour: int = Field(..., ge=0, le=23)
    label: str
    departing_count: int = Field(..., ge=0)
    active_en_route_count: int = Field(..., ge=0)


class HourlyScheduleResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    reference_time_ist: datetime
    weekday: str
    weekday_index: int = Field(..., ge=0, le=6)
    total_timetable_trains: int = Field(..., ge=0)
    scheduled_today_count: int = Field(..., ge=0)
    active_now_count: int = Field(..., ge=0)
    departing_this_hour: int = Field(..., ge=0)
    buckets: list[HourlyScheduleBucket]


class WeatherZoneItem(FrozenSchemaModel):
    zone_id: str
    zone_name: str
    region: str
    lat: float
    lng: float
    preset_id: ScenarioPresetId
    visibility_km: float
    temperature_c: float
    weather_code: int
    precipitation_mm: float
    disruption_factor: float
    delay_bias_minutes: int
    summary: str


class WeatherGridResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    source: str
    synced_at: datetime
    zones: list[WeatherZoneItem]


class CongestionHotspotItem(FrozenSchemaModel):
    section_key: str
    from_station: str
    to_station: str
    from_name: str
    to_name: str
    midpoint_lat: float
    midpoint_lng: float
    overlapping_trains: int = Field(..., ge=2)
    train_ids: list[str]
    min_headway_minutes: int = Field(..., ge=0)
    cascade_delay_minutes: int = Field(..., ge=0)
    severity: Literal["MODERATE", "SEVERE"]
    weather_summary: str


class LifecycleEventItem(FrozenSchemaModel):
    train_id: str
    train_name: str
    station_code: str
    time_hhmm: str
    event: Literal["SPAWNED", "COMPLETED"]


class NationalFleetTrainItem(FrozenSchemaModel):
    train_id: str
    train_name: str
    train_type: str
    days_mask: str
    days_label: str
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
    progress_pct: float
    speed_kmh: int
    scheduled_speed_kmh: int
    pace_status: PaceStatus
    delay_minutes_p50: int
    eta_next_stop_min: int
    geo_weather_summary: str
    geo_weather_preset: ScenarioPresetId
    headway_gap_minutes: int | None = None
    congestion_severity: Literal["NONE", "MODERATE", "SEVERE"] = "NONE"
    risk_band: RiskBand
    has_live_checkin: bool = False
    checkin_station_code: str | None = None
    is_newly_departed: bool = False
    is_custom: bool = False
    scheduled_departure_hhmm: str = ""
    scheduled_arrival_hhmm: str = ""


class NationalFleetSummary(FrozenSchemaModel):
    total_timetable_trains: int
    scheduled_today_count: int
    active_now_count: int
    departing_this_hour: int
    shown_trains_count: int
    moving_slow_count: int
    congestion_hotspots_count: int
    threatened_connections_count: int
    active_checkin_count: int
    newly_departed_count: int = 0
    recently_completed_count: int = 0


class NationalFleetResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    source_type: Literal["SCHEDULE_GEO_SIMULATION"] = "SCHEDULE_GEO_SIMULATION"
    weather_mode: Literal["LIVE_GRID", "ADMIN_OVERRIDE"]
    reference_time_ist: datetime
    weekday: str
    summary: NationalFleetSummary
    hourly_buckets: list[HourlyScheduleBucket]
    weather_grid: WeatherGridResponse
    congestion_hotspots: list[CongestionHotspotItem]
    lifecycle_events: list[LifecycleEventItem] = Field(default_factory=list)
    trains: list[NationalFleetTrainItem]


class TrainCheckinRequest(FrozenSchemaModel):
    station_code: str | None = Field(default=None, min_length=1, max_length=16)
    lat: float | None = Field(default=None, ge=5.0, le=38.0)
    lng: float | None = Field(default=None, ge=67.0, le=98.0)
    reported_delay_minutes: int = Field(default=0, ge=0, le=720)
    observed_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _require_station_or_coords(self) -> "TrainCheckinRequest":
        has_station = bool(self.station_code and self.station_code.strip())
        has_coords = self.lat is not None and self.lng is not None
        if not has_station and not has_coords:
            raise ValueError("Provide either station_code or both lat and lng for station snapping.")
        return self


class TrainCheckinResponse(FrozenSchemaModel):
    status: Literal["RECORDED"] = "RECORDED"
    train_id: str
    snapped_station_code: str
    snapped_station_name: str
    snap_distance_km: float
    reported_delay_minutes: int
    observed_at: datetime
    zone_weather_summary: str
    privacy_note: str = "Location snapped to station code; raw coordinates were not stored."


class JourneyCompareRequest(FrozenSchemaModel):
    origin_station: str = Field(..., min_length=2, max_length=16)
    destination_station: str = Field(..., min_length=2, max_length=16)
    journey_date: date
    limit: int = Field(default=8, ge=1, le=20)
    selected_train_id: str | None = Field(default=None, max_length=16)


class TrainFogOption(FrozenSchemaModel):
    train_id: str
    train_name: str
    train_type: str
    origin_station: str
    destination_station: str
    departure_hhmm: str
    arrival_hhmm: str
    days_label: str
    runs_on_date: bool
    fog_exposure_score: int = Field(..., ge=0, le=100)
    min_visibility_km: float = Field(..., ge=0.0, le=50.0)
    peak_fog_station: str
    peak_fog_station_name: str
    peak_fog_time_hhmm: str
    peak_fog_summary: str
    fog_risk_label: Literal["LOW FOG EXPOSURE", "MORNING/NIGHT MIST", "DENSE FOG RISK"]
    recommended_delay_minutes: int = Field(..., ge=0, le=300)
    weather_source: str
    is_best_pick: bool


class JourneyCompareResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    origin_station: str
    destination_station: str
    journey_date: date
    trains: list[TrainFogOption] = Field(default_factory=list)
    note: str = "Ranked by hourly Open-Meteo visibility, dew-point spread & humidity at each train's scheduled crossing time."
