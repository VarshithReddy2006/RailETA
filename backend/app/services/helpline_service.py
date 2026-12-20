"""Official Indian Railways Helpline Directory & Zero-PII AWS Issue Log."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import secrets
from typing import Any
from urllib.parse import quote
import uuid

from app.db import JourneyRepository, mask_email
from app.db.dynamodb_repo import normalize_utc_iso
from app.schemas import (
    HelplineChannelItem,
    HelplineDirectoryResponse,
    HelplineRequestCreate,
    HelplineTicketAdminResponse,
    HelplineTicketCreateResponse,
    HelplineTicketPublicResponse,
    OfflineSmsCommand,
    RiskBand,
)
from app.services.schedule_engine import get_schedule_index

logger = logging.getLogger("raileta.helpline")

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "railway_helplines.json"

_EMAIL_IN_TEXT_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INDIAN_MOBILE_IN_TEXT_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?([6-9]\d{9})(?!\d)")
_TEN_DIGIT_PNR_IN_TEXT_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")


@lru_cache(maxsize=1)
def load_helpline_fixture() -> dict[str, Any]:
    with _FIXTURE_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def mask_phone(raw_phone: str) -> str:
    """Keep country prefix and last 4 digits only; never store or return full phone numbers."""
    digits = re.sub(r"\D", "", raw_phone)
    last4 = digits[-4:] if len(digits) >= 4 else "****"
    return f"+91******{last4}"


def redact_pii_text(text: str) -> str:
    """Mask emails, Indian mobile numbers, and 10-digit PNRs inside free-text notes."""
    if not text:
        return ""
    masked = _EMAIL_IN_TEXT_RE.sub(lambda m: mask_email(m.group(0)), text)
    masked = _INDIAN_MOBILE_IN_TEXT_RE.sub(lambda m: mask_phone(m.group(1)), masked)
    masked = _TEN_DIGIT_PNR_IN_TEXT_RE.sub(lambda m: f"******{m.group(0)[-4:]}", masked)
    return masked


def hash_ticket_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_ticket_token(stored_hash: str | None, provided_token: str | None) -> bool:
    if not stored_hash or not provided_token:
        return False
    candidate_hash = hash_ticket_token(provided_token.strip())
    return hmac.compare_digest(stored_hash, candidate_hash)


def _lookup_station_name(station_code: str | None) -> str | None:
    if not station_code:
        return None
    clean = station_code.strip().upper()
    if not clean:
        return None
    try:
        st = get_schedule_index().station_by_code.get(clean)
        if st:
            return f"{st['n']} ({clean})"
    except Exception:
        pass
    return clean


def lookup_station_std_code(station_code: str | None) -> str | None:
    if not station_code:
        return None
    std_map = load_helpline_fixture().get("station_std_codes") or {}
    return std_map.get(station_code.strip().upper())


def build_helpline_directory(
    *,
    train_id: str | None = None,
    station_code: str | None = None,
    risk_band: RiskBand | None = None,
) -> HelplineDirectoryResponse:
    """Build official Indian Railways & IRCTC actions without storing or querying PNR."""
    fixture = load_helpline_fixture()
    channels = [HelplineChannelItem.model_validate(c) for c in fixture["channels"]]
    portals = fixture["portals"]

    clean_train = (train_id or "").strip().upper()
    clean_station = (station_code or "").strip().upper()
    has_journey = bool(clean_train or clean_station)

    train_token = clean_train or "<TRAIN-NO>"
    std_code = lookup_station_std_code(clean_station) if clean_station else None
    std_token = std_code or "<STD-CODE>"
    station_label = _lookup_station_name(clean_station) if clean_station else None

    is_connection_trouble = risk_band in (RiskBand.AT_RISK, RiskBand.HIGH_RISK, RiskBand.DEPARTED)
    if is_connection_trouble:
        rec_id = "14646_irctc"
        rec_reason = (
            f"Connection is {risk_band.value}: dial IRCTC 14646 or review cancellation & TDR rules "
            f"({portals['refund_rules_url']}), or dial 139 for station enquiry"
            + (f" near {station_label}." if station_label else ".")
        )
    elif has_journey:
        rec_id = "139_emergency"
        rec_reason = (
            f"Unified Indian Railways helpline 139 covers live train enquiry, coach assistance, "
            f"and Press 1 emergency help for {train_token}"
            + (f" near {station_label}." if station_label else ".")
        )
    else:
        rec_id = "139_emergency"
        rec_reason = (
            "Plan a journey to pre-fill your train & station. Dial 139 for Railways help or 14646 for IRCTC booking/TDR support."
        )

    spot_cmd = f"SPOT {train_token}"
    ad_cmd = f"AD {train_token} {std_token}"
    ad_description = (
        f"Check arrival/departure of {train_token} using station STD code {std_code} ({station_label})."
        if std_code and station_label
        else "Replace <STD-CODE> with the station's telephone STD code (e.g. 011 Delhi, 0512 Kanpur, 040 Hyderabad), not the station letters."
    )

    sms_commands = [
        OfflineSmsCommand(
            id="spot",
            label="Live Running Status (Offline SMS)",
            command_text=spot_cmd,
            sms_uri=f"sms:139?body={quote(spot_cmd)}",
            description=(
                f"Send to 139 without internet to check train {clean_train}."
                if clean_train
                else "Plan a journey to pre-fill, or replace <TRAIN-NO> with your 5-digit train number."
            ),
        ),
        OfflineSmsCommand(
            id="ad",
            label="Station Arrival/Departure (Offline SMS)",
            command_text=ad_cmd,
            sms_uri=f"sms:139?body={quote(ad_cmd)}",
            description=ad_description,
        ),
    ]

    summary_parts = [
        f"Train: {clean_train}" if clean_train else "Train: (Plan a journey to pre-fill)",
        f"Station / Hub: {station_label}" if station_label else "Station: (Not selected)",
    ]
    if risk_band is not None:
        summary_parts.append(f"Connection Status: {risk_band.value}")
    summary_parts.append("Issue: Assistance requested via RailETA.")
    prefilled_summary = " | ".join(summary_parts)

    mailto_subject = quote(
        f"IRCTC TDR / Assistance - Train {train_token}"
        + (f" ({station_label})" if station_label else "")
    )
    mailto_body = quote(
        "Hello IRCTC Support (sent from my IRCTC-registered email ID),\n\n"
        f"Train Number: {train_token}\n"
        f"Station: {station_label or '<Station>'}\n"
        + (f"Connection Status: {risk_band.value}\n" if risk_band else "")
        + f"Refund / TDR Rules Reference: {portals['refund_rules_url']}\n\n"
        "Please assist with TDR / train delay guidance.\n"
    )
    mailto_tdr_uri = f"mailto:{portals['irctc_tdr_email']}?subject={mailto_subject}&body={mailto_body}"

    spoken_script = (
        f"To contact Indian Railways"
        + (f" for train {clean_train}" if clean_train else "")
        + (f" near {station_label}" if station_label else "")
        + ", dial 139. Press 1 for medical or security emergencies, Press 2 for train enquiry. "
        "For IRCTC e-ticket and TDR refund questions, call 14646 or email etickets@irctc.co.in from your registered email ID."
    )

    return HelplineDirectoryResponse(
        has_journey_context=has_journey,
        resolved_std_code=std_code,
        recommended_channel_id=rec_id,
        recommended_reason=rec_reason,
        channels=channels,
        sms_commands=sms_commands,
        railmadad_url=portals["railmadad_url"],
        irctc_equery_url=portals["irctc_equery_url"],
        irctc_tdr_email=portals["irctc_tdr_email"],
        refund_rules_url=portals["refund_rules_url"],
        mailto_tdr_uri=mailto_tdr_uri,
        prefilled_complaint_summary=prefilled_summary,
        spoken_script=spoken_script,
    )


def dispatch_helpline_ticket(
    repo: JourneyRepository,
    req: HelplineRequestCreate,
    *,
    sns_publish=None,
) -> HelplineTicketCreateResponse:
    """Create a zero-PII helpline issue ticket in DynamoDB and return a one-time access token."""
    now_dt = datetime.now(timezone.utc)
    now_iso = normalize_utc_iso(now_dt)
    # Time-ordered microsecond hex prefix lets ScanIndexForward=False return newest tickets
    # without scanning the entire partition or adding a secondary index.
    ts_hex = f"{int(now_dt.timestamp() * 1_000_000):014x}"
    ticket_id = f"hlp_{ts_hex}_{uuid.uuid4().hex[:4]}"
    access_token = secrets.token_urlsafe(24)
    token_hash = hash_ticket_token(access_token)

    clean_train = req.train_id.strip().upper() if req.train_id and req.train_id.strip() else None
    clean_journey = req.journey_id.strip() if req.journey_id and req.journey_id.strip() else None
    clean_station = req.station_code.strip().upper() if req.station_code and req.station_code.strip() else None
    safe_notes = redact_pii_text(req.notes.strip())

    refund_url = load_helpline_fixture()["portals"]["refund_rules_url"]
    if req.category == "MISSED_CONNECTION_TDR":
        rec_action = (
            f"Dial 14646 or review official IRCTC refund/TDR deadlines ({refund_url}). "
            "If using etickets@irctc.co.in, email from your IRCTC-registered address only."
        )
    else:
        spot_hint = f"SPOT {clean_train}" if clean_train else "SPOT <TRAIN-NO>"
        rec_action = (
            f"Your anonymous ticket was logged for operator guidance. For direct rail updates dial 139 "
            f"or SMS '{spot_hint}' to 139."
        )

    dispatch_mode = "OPERATOR_QUEUE"
    if sns_publish is not None:
        subject = f"RailETA Helpline [{req.category}] {clean_train or 'GENERAL'}"[:100]
        msg = (
            f"Ticket: {ticket_id}\n"
            f"Category: {req.category}\n"
            f"Train: {clean_train or '-'}\n"
            f"Station: {clean_station or '-'}\n"
            f"Journey: {clean_journey or '-'}\n"
            f"Notes (PII-redacted): {safe_notes or 'None'}"
        )
        try:
            sns_publish(subject, msg)
            dispatch_mode = "SNS_OPERATOR_ALERT"
        except Exception as exc:
            logger.warning("SNS publish failed for helpline ticket=%s: %s", ticket_id, type(exc).__name__)

    record = {
        "ticket_id": ticket_id,
        "status": "OPEN",
        "category": req.category,
        "train_id": clean_train,
        "journey_id": clean_journey,
        "station_code": clean_station,
        "notes": safe_notes,
        "recommended_action": rec_action,
        "dispatch_mode": dispatch_mode,
        "operator_note": None,
        "access_token_hash": token_hash,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    saved = repo.save_helpline_ticket(ticket_id, record)
    logger.info(
        "helpline_ticket_created ticket=%s category=%s dispatch=%s",
        ticket_id,
        req.category,
        dispatch_mode,
    )
    public_fields = {k: saved[k] for k in HelplineTicketPublicResponse.model_fields if k in saved}
    return HelplineTicketCreateResponse.model_validate({**public_fields, "access_token": access_token})


def to_public_ticket(raw: dict[str, Any]) -> HelplineTicketPublicResponse:
    filtered = {k: raw[k] for k in HelplineTicketPublicResponse.model_fields if k in raw}
    return HelplineTicketPublicResponse.model_validate(filtered)


def to_admin_ticket(raw: dict[str, Any]) -> HelplineTicketAdminResponse:
    filtered = {k: raw[k] for k in HelplineTicketAdminResponse.model_fields if k in raw}
    return HelplineTicketAdminResponse.model_validate(filtered)
