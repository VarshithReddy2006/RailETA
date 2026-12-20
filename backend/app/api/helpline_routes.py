"""Public & Admin routes for Official Railway Helpline & Zero-PII Assistance Queue."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable

import boto3
from fastapi import APIRouter, Depends, Header, Query, Request

from app.api.admin_routes import require_admin_key
from app.api.routes import _http_error, get_journey_repository
from app.db import JourneyRepository
from app.schemas import (
    HelplineCategory,
    HelplineAdminUpdateRequest,
    HelplineDirectoryResponse,
    HelplineRequestCreate,
    HelplineTicketAdminResponse,
    HelplineTicketCreateResponse,
    HelplineTicketListResponse,
    HelplineTicketPublicResponse,
    HelplineTicketStatus,
    RiskBand,
)
from app.services.helpline_service import (
    build_helpline_directory,
    dispatch_helpline_ticket,
    to_admin_ticket,
    to_public_ticket,
    verify_ticket_token,
)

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
_HELPLINE_SNS_CACHE: dict[str, Any] = {}

SnsPublishFn = Callable[[str, str], Any]


def reset_helpline_rate_limit() -> None:
    """Clear per-IP helpline ticket rate-limit state and cached SNS client (for tests)."""
    with _RATE_LOCK:
        _REQUEST_TIMESTAMPS.clear()
    _HELPLINE_SNS_CACHE.clear()


def get_helpline_sns_publisher() -> SnsPublishFn | None:
    """Return a publisher for dedicated ``HELPLINE_SNS_TOPIC_ARN`` (never ``AlertsTopic``)."""
    topic_arn = os.environ.get("HELPLINE_SNS_TOPIC_ARN", "").strip()
    if not topic_arn:
        return None
    client = _HELPLINE_SNS_CACHE.get("default")
    if client is None:
        client = boto3.client("sns")
        _HELPLINE_SNS_CACHE["default"] = client

    def _publish(subject: str, message: str) -> dict[str, Any]:
        return client.publish(TopicArn=topic_arn, Subject=subject, Message=message)

    return _publish


def _client_ip(request: Request) -> str:
    """Resolve real caller IP from API Gateway sourceIp (never trusting X-Forwarded-For)."""
    aws_event = request.scope.get("aws.event")
    if isinstance(aws_event, dict):
        src_ip = (
            aws_event.get("requestContext", {})
            .get("http", {})
            .get("sourceIp")
        )
        if isinstance(src_ip, str) and src_ip.strip():
            return src_ip.strip()
    return request.client.host if request.client and request.client.host else "unknown"


def _enforce_rate_limit(ip: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        recent = [ts for ts in _REQUEST_TIMESTAMPS.get(ip, []) if now - ts < _RATE_WINDOW_SECONDS]
        if len(recent) >= _MAX_TICKETS_PER_IP:
            _REQUEST_TIMESTAMPS[ip] = recent
            raise _http_error(
                429,
                "HELPLINE_RATE_LIMITED",
                "Too many support tickets from this IP. Dial 139 or 14646 directly.",
            )
        recent.append(now)
        _REQUEST_TIMESTAMPS[ip] = recent


@helpline_public_router.get("/v1/helpline/directory", response_model=HelplineDirectoryResponse)
def get_helpline_directory(
    train_id: str | None = Query(default=None, max_length=20),
    station_code: str | None = Query(default=None, max_length=16),
    risk_band: RiskBand | None = Query(default=None),
) -> HelplineDirectoryResponse:
    """Return official Indian Railways/IRCTC channels and offline 139 SMS templates."""
    return build_helpline_directory(
        train_id=train_id,
        station_code=station_code,
        risk_band=risk_band,
    )


@helpline_public_router.post("/v1/helpline/requests", response_model=HelplineTicketCreateResponse)
def create_helpline_request(
    request: Request,
    body: HelplineRequestCreate,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketCreateResponse:
    """Create a zero-PII helpline issue ticket and return a one-time ownership token."""
    _enforce_rate_limit(_client_ip(request))
    sns_pub = get_helpline_sns_publisher()
    return dispatch_helpline_ticket(repo, body, sns_publish=sns_pub)


@helpline_public_router.get(
    "/v1/helpline/requests/{ticket_id}",
    response_model=HelplineTicketPublicResponse,
)
def get_helpline_request_status(
    ticket_id: str,
    x_ticket_token: str | None = Header(default=None, alias="X-Ticket-Token"),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketPublicResponse:
    """Poll status of a passenger issue ticket (requires matching ``X-Ticket-Token``)."""
    item = repo.get_helpline_ticket(ticket_id)
    if item is None or not verify_ticket_token(item.get("access_token_hash"), x_ticket_token):
        raise _http_error(404, "TICKET_NOT_FOUND", f"Helpline ticket '{ticket_id}' was not found.")
    return to_public_ticket(item)


@helpline_admin_router.get("/helpline/requests", response_model=HelplineTicketListResponse)
def list_admin_helpline_requests(
    status: HelplineTicketStatus | None = Query(default=None),
    category: HelplineCategory | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=32),
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketListResponse:
    """List passenger helpline issue tickets for Admin Operations with filter & pagination."""
    raw_items, next_cursor, total_matching = repo.list_helpline_tickets(
        status=status,
        category=category,
        limit=limit,
        cursor=cursor,
    )
    return HelplineTicketListResponse(
        tickets=[to_admin_ticket(t) for t in raw_items],
        next_cursor=next_cursor,
        total_matching=total_matching,
    )


@helpline_admin_router.patch(
    "/helpline/requests/{ticket_id}",
    response_model=HelplineTicketAdminResponse,
)
def update_admin_helpline_request(
    ticket_id: str,
    body: HelplineAdminUpdateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> HelplineTicketAdminResponse:
    """Atomically acknowledge or resolve a passenger helpline ticket."""
    updated = repo.update_helpline_ticket_status(
        ticket_id,
        status=body.status,
        operator_note=body.operator_note,
    )
    if updated is None:
        raise _http_error(404, "TICKET_NOT_FOUND", f"Helpline ticket '{ticket_id}' was not found.")
    logger.info("helpline_ticket_updated ticket=%s status=%s", ticket_id, body.status)
    return to_admin_ticket(updated)
