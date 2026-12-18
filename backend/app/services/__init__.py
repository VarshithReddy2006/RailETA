"""Domain service exports for RailETA."""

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
from .propagation import PropagationError, PropagationResult, propagate_route
from .scenario_adapter import ScenarioApplication, ScenarioError, apply_scenario

__all__ = [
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
    "evaluate_connection_risk",
    "get_alternatives",
    "get_route_for_journey",
    "get_station_transfer_config",
    "get_train_updates",
    "normalize_update",
    "propagate_route",
]
