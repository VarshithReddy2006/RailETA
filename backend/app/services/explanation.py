"""Human-readable prediction explanation engine (Day 3 Block 4A / FR-06 / TRD Sec 4).

Owner: Shashank.
Produces at least 3 deterministic ExplanationDriver records summarizing initial delay,
route/disruption/dwell propagation, provenance/freshness, and model limitations.
"""

from __future__ import annotations

import math
from typing import Sequence

from app.schemas import (
    ExplanationDriver,
    FreshnessStatus,
    PredictionMethod,
    SourceProvenance,
    SourceType,
    StationPropagation,
)
from app.services.propagation import PropagationResult


def _format_signed_minutes(minutes: int) -> str:
    return f"+{minutes} min" if minutes >= 0 else f"{minutes} min"


def generate_explanation(
    propagation: PropagationResult,
    provenance: SourceProvenance,
    *,
    sections_override: Sequence[StationPropagation] | None = None,
) -> list[ExplanationDriver]:
    """Generate >= 3 transparent, deterministic ExplanationDriver items for a forecast."""
    active_sections = list(sections_override) if sections_override is not None else propagation.sections
    disrupted_count = max(
        propagation.disrupted_section_count,
        sum(1 for sec in active_sections if sec.is_disrupted),
    )

    spread_minutes = max(
        0,
        round((propagation.arrival.p90 - propagation.arrival.p10).total_seconds() / 60.0),
    )
    remaining_sections = len(propagation.section_predictions)

    # 1. Initial Delay Anchor (kept at index 0 for API/test consistency)
    anchor_delay = int(propagation.anchor_delay_minutes)
    drivers: list[ExplanationDriver] = [
        ExplanationDriver(
            factor="Initial Delay Anchor",
            impact_label=_format_signed_minutes(anchor_delay),
            description=(
                f"Anchored at {propagation.anchor_station} using "
                f"{provenance.type.value.lower()} delay of {anchor_delay} minutes."
            ),
        )
    ]

    # 2. Corridor Disruption Factor (if disruption multiplier != 1.0 or disrupted segments exist)
    if not math.isclose(propagation.disruption_factor, 1.0, rel_tol=1e-6) or disrupted_count > 0:
        drivers.append(
            ExplanationDriver(
                factor="Corridor Disruption Factor",
                impact_label=f"{propagation.disruption_factor:.2f}x",
                description=(
                    f"Disruption multiplier {propagation.disruption_factor:.2f}x applied across "
                    f"{disrupted_count} fog/disruption-prone corridor section(s), producing a "
                    f"{spread_minutes} min P10-P90 uncertainty window."
                ),
            )
        )

    # 3. Dwell & Downstream Section Propagation
    dwell_min = int(propagation.total_intermediate_dwell_minutes)
    drivers.append(
        ExplanationDriver(
            factor="Dwell & Section Propagation",
            impact_label=f"{remaining_sections} seg / {dwell_min}m dwell",
            description=(
                f"Propagated through {remaining_sections} remaining section(s) with "
                f"{dwell_min} min scheduled intermediate dwell via {propagation.num_samples} "
                f"Monte Carlo samples ({spread_minutes} min P10-P90 arrival range)."
            ),
        )
    )

    # 4. Data Provenance & Freshness Notice
    if provenance.type == SourceType.SIMULATED:
        freshness_note = (
            "Simulated stale observation widens upper arrival uncertainty."
            if provenance.freshness == FreshnessStatus.STALE
            else "Generated from simulated demo scenario inputs, not live railway telemetry."
        )
        provenance_impact = (
            "SIMULATED (STALE)"
            if provenance.freshness == FreshnessStatus.STALE
            else SourceType.SIMULATED.value
        )
    else:
        age_txt = (
            f", age {provenance.age_minutes:.1f} min"
            if provenance.age_minutes is not None
            else ""
        )
        stale_txt = (
            " Observation is STALE; uncertainty window has been widened."
            if provenance.freshness == FreshnessStatus.STALE
            else ""
        )
        freshness_note = (
            f"Forecast uses {provenance.type.value.lower()} updates from {provenance.name} "
            f"(freshness: {provenance.freshness.value}{age_txt}).{stale_txt}"
        )
        provenance_impact = f"{provenance.type.value} · {provenance.freshness.value}"

    drivers.append(
        ExplanationDriver(
            factor="Data Provenance & Freshness",
            impact_label=provenance_impact,
            description=freshness_note,
        )
    )

    # 5. Model Method, Feature Context & Limitations
    fallback_note = ""
    if any(
        w in propagation.warnings
        for w in ("ML_FALLBACK_TO_BASELINE", "LIGHTGBM_UNAVAILABLE_FALLBACK")
    ):
        fallback_note = " Requested ML model was unavailable; fell back safely to baseline."

    if propagation.method == PredictionMethod.LIGHTGBM_QUANTILE:
        method_desc = (
            f"Experimental LightGBM quantile models ({propagation.model_version}) using section "
            "runtime, time-of-day, delay trend, dwell, and disruption features. Assumes "
            f"independent section draws across Monte Carlo trajectories.{fallback_note}"
        )
    else:
        method_desc = (
            f"Deterministic scheduled-runtime baseline ({propagation.model_version}) with "
            "Monte Carlo quantile aggregation assuming independent section draws. Decision-support "
            f"range only; not an official railway arrival guarantee.{fallback_note}"
        )

    drivers.append(
        ExplanationDriver(
            factor="Model Method & Limitations",
            impact_label=propagation.method.value,
            description=method_desc,
        )
    )

    return drivers
