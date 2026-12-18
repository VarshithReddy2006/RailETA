"""Admin Operations Control Center FastAPI routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.routes import get_journey_repository
from app.db import JourneyRepository
from app.schemas import (
    AdminFleetResponse,
    AdminWeatherConfig,
    AdminWeatherUpdateRequest,
    FleetTrainCreateRequest,
)
from app.services.fleet_service import (
    add_custom_fleet_train,
    build_admin_fleet_response,
    build_weather_config,
    get_active_weather,
)

admin_router = APIRouter(prefix="/v1/admin", tags=["admin"])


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
    return build_admin_fleet_response(repo)


@admin_router.post("/fleet/trains", response_model=AdminFleetResponse)
def create_custom_fleet_train(
    body: FleetTrainCreateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Add a new train to the live Admin simulation fleet and return updated fleet."""
    try:
        return add_custom_fleet_train(repo, body)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_CUSTOM_TRAIN", "message": str(exc)},
        ) from exc


@admin_router.delete("/fleet/trains/{train_id}", response_model=AdminFleetResponse)
def remove_custom_fleet_train(
    train_id: str,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> AdminFleetResponse:
    """Remove a custom Admin-added train from the simulation fleet."""
    repo.delete_custom_fleet_train(train_id)
    return build_admin_fleet_response(repo)
