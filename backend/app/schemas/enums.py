"""Frozen domain enumerations for RailETA (Phase 0 / D2 contract)."""

from enum import Enum


class SourceType(str, Enum):
    """Data provenance mode."""

    LIVE = "LIVE"
    CROWDSOURCED = "CROWDSOURCED"
    HISTORICAL = "HISTORICAL"
    SIMULATED = "SIMULATED"


class FreshnessStatus(str, Enum):
    """Observation freshness state relative to configured policy threshold."""

    FRESH = "FRESH"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class RiskBand(str, Enum):
    """Threshold-based connection feasibility band (not a calibrated probability)."""

    SAFE = "SAFE"
    AT_RISK = "AT_RISK"
    HIGH_RISK = "HIGH_RISK"
    DEPARTED = "DEPARTED"


class PredictionMethod(str, Enum):
    """Model/algorithm used to produce section and route quantiles."""

    BASELINE = "BASELINE"
    LIGHTGBM_QUANTILE = "LIGHTGBM_QUANTILE"


class TransferSource(str, Enum):
    """Provenance of minimum transfer time M."""

    STATION_CONFIG = "STATION_CONFIG"
    USER_CONFIGURED = "USER_CONFIGURED"


class ScenarioPresetId(str, Enum):
    """Built-in demo scenario presets."""

    CLEAR = "clear"
    MODERATE_DELAY = "moderate_delay"
    WINTER_FOG = "winter_fog"
    SEVERE_FOG = "severe_fog"


class AlertChannel(str, Enum):
    """Supported alert notification channels."""

    EMAIL = "EMAIL"


class AlertThreshold(str, Enum):
    """Risk-band trigger thresholds for notifications."""

    AT_RISK = "AT_RISK"
    HIGH_RISK = "HIGH_RISK"


class AlertStatus(str, Enum):
    """Alert subscription status."""

    SUBSCRIBED = "SUBSCRIBED"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
