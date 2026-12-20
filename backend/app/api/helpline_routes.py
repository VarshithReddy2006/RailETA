"""Public & Admin routes for the Working Indian Railways Helpline."""

from __future__ import annotations

import logging
import threading
import time

from fastapi import APIRouter, Depends, Query, Request

from app.api.admin_routes import require_admin_key
from app.api.routes import _http_error, get_journey_repository, get_sns_publisher
from app.db import JourneyRepository
from app.schemas import (
    HelplineAdminUpdateRequest,
    HelplineDirectoryResponse,
    HelplineRequestCreate,
    HelplineTicketListResponse,
    HelplineTicketResponse,
    RiskBand,
)
from app.services.helpline_service import build_helpline_directory, dispatch_helpline_ticket

logger = logging.getLogger("raileta.helpline")

helpline_public_router = APIRouter()
helpline_admin_router = APIRouter(
    prefix="/v1/admin",
    dependencies=[Depends(require_admin_key)],
)

_RATE_WINDOW_SECONDS = 600.0
_MAX_TICKETS_PER_IP = 5
_RATE_LOCK = threading.Lock()
_REQUEST_TIMESTAMPS: dict[str, list[float]] = {}


def reset_helpline_rate_limit() -> None:
    """Clear per-IP helpline ticket rate-limit state (for test isolation)."""
    with _RATE_LOCK:
        _REQUEST_TIMESTAMPS.clear()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _enforce_rate_limit(ip: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        recent = [ts for ts in _REQUEST_TIMESTAMPS.get(ip, []) if now - ts < _RATE_WINDOW_SECONDS]
        if len(recent) >= _MAX_TICKETS_PER_IP:
            _REQUEST_TIMESTAMPS[ip] = recent
            raise _http_error(
                429,
                "HELPLINE_RATE_LIMITED",
                "Too many helpline callback requests from this IP. Please dial 139 or 14646 directly.",
            )
        recent.append(now)
        _REQUEST_TIMESTAMPS[ip] = recent


@helpline_public_router.get("/v1/helpline/directory", response_model=HelplineDirectoryResponse)
def get_helpline_directory(
    train_id: str | None = Query(default=None, max_length=20),
    station_code: str | None = Query(default=None, max_length=16),
    risk_band: RiskBand | None = Query(default=None),
    pnr: str | None = Query(default=None, max_length=16),
) -> HelplineDirectoryResponse:
    """Return official Indian Railways/IRCTC helplines + pre-filled offline 139 SMS commands."""
    return build_helpline_directory(
        train_id=train_id,
        station_code=station_code,
        risk_band=risk_band,
        pnr=pnr,
    )


@helpline_public_router.post("/v1/helpline/requests", response_model=HelplineTicketResponse)
def create_helpline_request(
    request: Request,
    body: HelplineRequestCreate,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketResponse:
    """Create a tracked helpline support ticket and notify operators via AWS SNS."""
    _enforce_rate_limit(_client_ip(request))
    sns_pub = None
    try:
        sns_pub = get_sns_publisher()
    except RuntimeError:
        sns_pub = None
    return dispatch_helpline_ticket(repo, body, sns_publish=sns_pub)


@helpline_public_router.get("/v1/helpline/requests/{ticket_id}", response_model=HelplineTicketResponse)
def get_helpline_request_status(
    ticket_id: str,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketResponse:
    """Poll live status of a passenger helpline ticket."""
    item = repo.get_helpline_ticket(ticket_id)
    if item is None:
        raise _http_error(404, "TICKET_NOT_FOUND", f"Helpline ticket '{ticket_id}' was not found.")
    return HelplineTicketResponse.model_validate(item)


@helpline_admin_router.get("/helpline/requests", response_model=HelplineTicketListResponse)
def list_admin_helpline_requests(
    limit: int = Query(default=40, ge=1, le=100),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketListResponse:
    """List passenger helpline tickets in the Admin Operations Control Center."""
    raw = repo.list_helpline_tickets(limit=limit)
    return HelplineTicketListResponse(
        tickets=[HelplineTicketResponse.model_validate(t) for t in raw]
    )


@helpline_admin_router.patch(
    "/helpline/requests/{ticket_id}",
    response_model=HelplineTicketResponse,
)
def update_admin_helpline_request(
    ticket_id: str,
    body: HelplineAdminUpdateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketResponse:
    """Acknowledge or resolve a passenger helpline ticket with an operator note."""
    updated = repo.update_helpline_ticket_status(
        ticket_id,
        status=body.status,
        operator_note=body.operator_note,
    )
    if updated is None:
        raise _http_error(404, "TICKET_NOT_FOUND", f"Helpline ticket '{ticket_id}' was not found.")
    logger.info("helpline_ticket_updated ticket=%s status=%s", ticket_id, body.status)
    return HelplineTicketResponse.model_validate(updated)
