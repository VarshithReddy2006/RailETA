"""Domain service exports for RailETA."""

from .alert_logic import (
    ALERT_DISCLAIMER,
    AlertLogicError,
    AlertNotification,
    evaluate_and_format_alert,
    format_alert_message,
    should_trigger_alert,
)
from .alternatives import AlternativesError, get_alternatives
from .connection_risk import ConnectionRiskError, evaluate_connection_risk
from .data_provider import (
    DataProviderError,
    RecordValidationError,
    RouteNotFoundError,
    compute_source_provenance,
    get_route_for_journey,
    get_station_transfer_config,
    get_train_updates,
    normalize_update,
)
from .explanation import generate_explanation
from .propagation import PropagationError, PropagationResult, propagate_route
from .scenario_adapter import ScenarioApplication, ScenarioError, apply_scenario

__all__ = [
    "ALERT_DISCLAIMER",
    "AlertLogicError",
    "AlertNotification",
    "AlternativesError",
    "ConnectionRiskError",
    "DataProviderError",
    "PropagationError",
    "PropagationResult",
    "RecordValidationError",
    "RouteNotFoundError",
    "ScenarioApplication",
    "ScenarioError",
    "apply_scenario",
    "compute_source_provenance",
    "evaluate_and_format_alert",
    "evaluate_connection_risk",
    "format_alert_message",
    "generate_explanation",
    "get_alternatives",
    "get_route_for_journey",
    "get_station_transfer_config",
    "get_train_updates",
    "normalize_update",
    "propagate_route",
    "should_trigger_alert",
]
