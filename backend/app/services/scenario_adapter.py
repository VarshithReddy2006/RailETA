"""Scenario simulation adapter locking SIMULATED provenance (Owner: Trishank, Phase 2E / T2.2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from app.schemas import (
    CanonicalUpdate,
    FreshnessStatus,
    ScenarioInput,
    ScenarioPresetId,
    SourceProvenance,
    SourceType,
)
from app.services.data_provider import (
    RecordValidationError,
    get_route_for_journey,
    load_scenarios_fixture,
    normalize_update,
)

DEFAULT_SCENARIO_SOURCE_NAME = "RailETA Winter Hacks Scenario Simulator"


class ScenarioError(ValueError):
    """Raised when scenario parameters or preset identifiers are invalid."""


@dataclass(frozen=True)
class ScenarioApplication:
    """Normalized simulated update and provenance context for prediction services."""

    train_id: str
    preset_id: ScenarioPresetId | None
    initial_delay_minutes: int
    disruption_factor: float
    simulate_stale: bool
    scenario_input: ScenarioInput
    update: CanonicalUpdate
    provenance: SourceProvenance
    warnings: list[str]


def _ensure_utc(dt: datetime, field_name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ScenarioError(f"{field_name} must be timezone-aware (ISO-8601 with offset).")
    return dt.astimezone(timezone.utc)


def apply_scenario(
    train_id: str,
    delay_minutes: int | None = None,
    disruption_factor: float | None = None,
    preset_id: ScenarioPresetId | str | None = None,
    *,
    station_code: str | None = None,
    origin_station: str | None = None,
    destination_station: str | None = None,
    journey_date: date | None = None,
    simulate_stale: bool = False,
    retrieved_at: datetime | None = None,
) -> ScenarioApplication:
    """Build a SIMULATED update and provenance block from a preset and/or overrides.

    Invariants:
      - source_type is ALWAYS forced to SourceType.SIMULATED (never LIVE).
      - quality_flags and warnings ALWAYS include "SIMULATED_INPUT".
    """
    clean_train = train_id.strip().upper()
    if not clean_train:
        raise ScenarioError("train_id must not be blank.")

    presets: dict[str, Any] = load_scenarios_fixture().get("presets", {})
    resolved_preset: ScenarioPresetId | None = None
    preset_cfg: dict[str, Any] = {}

    if preset_id is not None:
        preset_key = preset_id.value if isinstance(preset_id, ScenarioPresetId) else str(preset_id).strip().lower()
        if preset_key not in presets:
            raise ScenarioError(f"Unknown scenario preset_id: {preset_id!r}")
        resolved_preset = ScenarioPresetId(preset_key)
        preset_cfg = presets[preset_key]

    effective_delay = (
        delay_minutes
        if delay_minutes is not None
        else int(preset_cfg.get("initial_delay_minutes", 0))
    )
    if effective_delay < 0 or effective_delay > 1440:
        raise ScenarioError("delay_minutes must be between 0 and 1440.")

    effective_disruption = (
        float(disruption_factor)
        if disruption_factor is not None
        else float(preset_cfg.get("disruption_factor", 1.0))
    )
    if effective_disruption < 0.5 or effective_disruption > 5.0:
        raise ScenarioError("disruption_factor must be between 0.5 and 5.0.")

    ref_retrieved = (
        _ensure_utc(retrieved_at, "retrieved_at")
        if retrieved_at is not None
        else datetime.now(timezone.utc)
    )

    anchor_station = station_code.strip().upper() if station_code else None
    scheduled_arrival: datetime | None = None

    if origin_station and destination_station and journey_date:
        route = get_route_for_journey(clean_train, origin_station, destination_station, journey_date)
        first_stop = route["stops"][0]
        anchor_station = anchor_station or first_stop["station_code"]
        scheduled_arrival = first_stop["scheduled_arrival"]
    elif not anchor_station:
        anchor_station = "SIM"

    # Simulated updates always force SIMULATED provenance and SIMULATED_INPUT flag.
    flags = ["SIMULATED_INPUT"]
    warnings = ["SIMULATED_INPUT"]
    if simulate_stale:
        flags.append("STALE")
        warnings.append("STALE_OBSERVATION")

    try:
        update = normalize_update(
            {
                "train_id": clean_train,
                "station_code": anchor_station,
                "observed_at": ref_retrieved,
                "scheduled_arrival": scheduled_arrival,
                "actual_or_reported_arrival": None,
                "delay_minutes": effective_delay,
                "source_type": SourceType.SIMULATED.value,
                "source_name": DEFAULT_SCENARIO_SOURCE_NAME,
                "retrieved_at": ref_retrieved,
                "quality_flags": flags,
            }
        )
    except RecordValidationError as exc:
        raise ScenarioError(str(exc)) from exc

    # Explicit defensive assertion: simulated outputs can never leak as LIVE.
    if update.source_type != SourceType.SIMULATED or "SIMULATED_INPUT" not in update.quality_flags:
        raise ScenarioError("Provenance invariant failure on simulated update.")

    provenance = SourceProvenance(
        type=SourceType.SIMULATED,
        name=DEFAULT_SCENARIO_SOURCE_NAME,
        observed_at=None,
        retrieved_at=ref_retrieved,
        freshness=FreshnessStatus.STALE if simulate_stale else FreshnessStatus.NOT_APPLICABLE,
        age_minutes=None,
    )

    scenario_input = ScenarioInput(
        mode="SIMULATED",
        preset_id=resolved_preset,
        initial_delay_minutes=effective_delay,
        disruption_factor=effective_disruption,
        simulate_stale=simulate_stale,
    )

    return ScenarioApplication(
        train_id=clean_train,
        preset_id=resolved_preset,
        initial_delay_minutes=effective_delay,
        disruption_factor=effective_disruption,
        simulate_stale=simulate_stale,
        scenario_input=scenario_input,
        update=update,
        provenance=provenance,
        warnings=warnings,
    )
