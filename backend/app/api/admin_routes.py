"""Admin Operations Control Center FastAPI routes.

Security notes:
- All /v1/admin/* routes fail closed unless APP_ENV is explicitly local/dev/test/mock
  (and not running inside AWS Lambda) or ADMIN_API_KEY is configured.
- The failed-auth lockout below is per-instance, in-memory, and best-effort across
  warm workers; API Gateway RouteSettings in infra/template.yaml provide edge throttling
  for /v1/admin/{proxy+}.
"""

from __future__ import annotations

import hmac
import logging
import os
import threading
import time

from fastapi import APIRouter, Depends, Header, Request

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

logger = logging.getLogger("raileta.admin")

_DEV_APP_ENVS = frozenset({"dev", "development", "local", "test", "mock"})
_FAILED_AUTH_WINDOW_SECONDS = 60.0
_MAX_FAILED_AUTH_ATTEMPTS = 5
_FAILED_AUTH_DELAY_SECONDS = 0.05
_FAILED_AUTH_LOCK = threading.Lock()
# Best-effort, per-instance failed-attempt tracker (not shared across Lambda workers).
_FAILED_AUTH_ATTEMPTS: dict[str, list[float]] = {}


def reset_admin_auth_rate_limit() -> None:
    """Clear per-IP failed authentication tracking (used in test isolation)."""
    with _FAILED_AUTH_LOCK:
        _FAILED_AUTH_ATTEMPTS.clear()


def _is_non_dev_mode() -> bool:
    """Fail closed unless APP_ENV explicitly opts into dev/local/test/mock outside Lambda."""
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
        return True
    app_env = os.environ.get("APP_ENV", "").strip().lower()
    return app_env not in _DEV_APP_ENVS


def _record_failed_attempt(client_ip: str, now: float) -> int:
    with _FAILED_AUTH_LOCK:
        recent = [
            ts
            for ts in _FAILED_AUTH_ATTEMPTS.get(client_ip, [])
            if (now - ts) < _FAILED_AUTH_WINDOW_SECONDS
        ]
        recent.append(now)
        _FAILED_AUTH_ATTEMPTS[client_ip] = recent
        return len(recent)


def _clear_failed_attempts(client_ip: str) -> None:
    with _FAILED_AUTH_LOCK:
        _FAILED_AUTH_ATTEMPTS.pop(client_ip, None)


def require_admin_key(
    request: Request,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> None:
    """Enforce X-Admin-Key, only counting/rate-limiting failed attempts, and emit audit logs."""
    client_ip = (request.client.host if request.client else "") or "unknown"
    now = time.monotonic()

    expected_key = os.environ.get("ADMIN_API_KEY", "").strip()
    provided_key = (x_admin_key or "").strip()

    if not expected_key:
        if _is_non_dev_mode():
            raise _http_error(
                403,
                "ADMIN_AUTH_DISABLED",
                "ADMIN_API_KEY is not configured for this environment.",
            )
        auth_outcome = "dev_bypass"
    else:
        # Check the key FIRST so valid credentials are never blocked by prior IP failures.
        if provided_key and hmac.compare_digest(
            provided_key.encode("utf-8"), expected_key.encode("utf-8")
        ):
            _clear_failed_attempts(client_ip)
            auth_outcome = "authenticated"
        else:
            failures = _record_failed_attempt(client_ip, now)
            time.sleep(_FAILED_AUTH_DELAY_SECONDS)
            if failures > _MAX_FAILED_AUTH_ATTEMPTS:
                raise _http_error(
                    429,
                    "ADMIN_RATE_LIMITED",
                    "Too many failed admin authentication attempts. Retry after cooldown.",
                )
            if not provided_key:
                raise _http_error(401, "ADMIN_AUTH_REQUIRED", "Missing X-Admin-Key header.")
            raise _http_error(403, "ADMIN_AUTH_INVALID", "Invalid X-Admin-Key header.")

    if request.method in {"POST", "DELETE"}:
        request_id = (
            getattr(request.state, "request_id", None)
            or request.headers.get("X-Request-ID")
            or "-"
        )
        logger.info(
            "admin_audit request_id=%s method=%s route=%s auth_outcome=%s",
            request_id,
            request.method,
            request.url.path,
            auth_outcome,
        )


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
    # FleetConflictError subclasses ValueError: keep specific 409 catch before ValueError -> 422.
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
    # FleetConflictError and FleetNotFoundError subclass ValueError: catch both before 422.
    except FleetConflictError as exc:
        raise _http_error(409, "TRAIN_CONFLICT", str(exc)) from exc
    except FleetNotFoundError as exc:
        raise _http_error(404, "TRAIN_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, "INVALID_CUSTOM_TRAIN", str(exc)) from exc
