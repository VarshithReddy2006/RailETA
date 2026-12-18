"""Admin Operations Control Center FastAPI routes."""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Depends, Header

from app.api.routes import _http_error, get_journey_repository
from app.db import JourneyRepository
from app.schemas import (
    AdminFleetResponse,
    AdminWeatherConfig,
    AdminWeatherUpdateRequest,
    FleetTrainCreateRequest,
)
from app.services.fleet_service import (
    FleetConflictError,
    FleetNotFoundError,
    add_custom_fleet_train,
    build_admin_fleet_response,
    build_weather_config,
    delete_custom_fleet_train_by_id,
    get_active_weather,
    invalidate_fleet_cache,
)


def _is_non_dev_mode() -> bool:
    app_env = os.environ.get("APP_ENV", "").strip().lower()
    if app_env in {"aws", "prod", "production", "staging"}:
        return True
    if app_env in {"dev", "development", "local", "test", "mock"}:
        return False
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
        return True
    if os.environ.get("DYNAMODB_TABLE", "").strip() or os.environ.get("DYNAMODB_TABLE_NAME", "").strip():
        return True
    return False


def require_admin_key(
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> None:
    """Enforce X-Admin-Key when configured or whenever running outside local dev/mock."""
    expected_key = os.environ.get("ADMIN_API_KEY", "").strip()
    if not expected_key:
        if _is_non_dev_mode():
            raise _http_error(
                403,
                "ADMIN_AUTH_DISABLED",
                "ADMIN_API_KEY is not configured for this environment.",
            )
        return

    provided_key = (x_admin_key or "").strip()
    if not provided_key:
        raise _http_error(401, "ADMIN_AUTH_REQUIRED", "Missing X-Admin-Key header.")
    if not hmac.compare_digest(provided_key.encode("utf-8"), expected_key.encode("utf-8")):
        raise _http_error(403, "ADMIN_AUTH_INVALID", "Invalid X-Admin-Key header.")


admin_router = APIRouter(
    prefix="/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin_key)],
)


@admin_router.get("/fleet", response_model=AdminFleetResponse)
def get_admin_fleet(
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Return all tracked corridor trains, speed/pace status, ETA quantiles, and weather."""
    return build_admin_fleet_response(repo)


@admin_router.get("/weather", response_model=AdminWeatherConfig)
def get_admin_weather(
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminWeatherConfig:
    """Return active Admin corridor weather broadcast (from DynamoDB or default)."""
    return get_active_weather(repo)


@admin_router.post("/weather", response_model=AdminFleetResponse)
def update_admin_weather(
    body: AdminWeatherUpdateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Persist corridor weather broadcast in DynamoDB and return recalculated fleet."""
    config = build_weather_config(body)
    repo.save_corridor_weather(config.model_dump(mode="json"))
    invalidate_fleet_cache()
    return build_admin_fleet_response(repo)


@admin_router.post("/fleet/trains", response_model=AdminFleetResponse)
def create_custom_fleet_train(
    body: FleetTrainCreateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Add a new train to the live Admin simulation fleet and return updated fleet."""
    try:
        return add_custom_fleet_train(repo, body)
    except FleetConflictError as exc:
        raise _http_error(409, "TRAIN_CONFLICT", str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, "INVALID_CUSTOM_TRAIN", str(exc)) from exc


@admin_router.delete("/fleet/trains/{train_id}", response_model=AdminFleetResponse)
def remove_custom_fleet_train(
    train_id: str,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Remove a custom Admin-added train from the simulation fleet."""
    try:
        return delete_custom_fleet_train_by_id(repo, train_id)
    except FleetConflictError as exc:
        raise _http_error(409, "TRAIN_CONFLICT", str(exc)) from exc
    except FleetNotFoundError as exc:
        raise _http_error(404, "TRAIN_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, "INVALID_CUSTOM_TRAIN", str(exc)) from exc
