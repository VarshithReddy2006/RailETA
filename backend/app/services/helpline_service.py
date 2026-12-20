"""Official Indian Railways Helpline Directory & Zero-Cost AWS Support Dispatch."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote
import uuid

from app.db import JourneyRepository, mask_email
from app.db.dynamodb_repo import normalize_utc_iso
from app.schemas import (
    HelplineChannelItem,
    HelplineDirectoryResponse,
    HelplineRequestCreate,
    HelplineTicketResponse,
    OfflineSmsCommand,
    RiskBand,
)
from app.services.schedule_engine import get_schedule_index

logger = logging.getLogger("raileta.helpline")

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "railway_helplines.json"


@lru_cache(maxsize=1)
def load_helpline_fixture() -> dict[str, Any]:
    with _FIXTURE_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def mask_phone(raw_phone: str) -> str:
    """Keep country prefix and last 4 digits only; never expose full mobile numbers."""
    digits = re.sub(r"\D", "", raw_phone)
    last4 = digits[-4:] if len(digits) >= 4 else "****"
    return f"+91******{last4}"


def mask_contact(method: str, value: str) -> str:
    if method == "EMAIL":
        return mask_email(value)
    return mask_phone(value)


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


def build_helpline_directory(
    *,
    train_id: str | None = None,
    station_code: str | None = None,
    risk_band: RiskBand | None = None,
    pnr: str | None = None,
) -> HelplineDirectoryResponse:
    """Build context-aware official Indian Railways & IRCTC actions."""
    fixture = load_helpline_fixture()
    channels = [HelplineChannelItem.model_validate(c) for c in fixture["channels"]]
    portals = fixture["portals"]

    clean_train = (train_id or "").strip().upper() or "12302"
    clean_station = (station_code or "").strip().upper() or "CNB"
    station_label = _lookup_station_name(clean_station) or clean_station
    clean_pnr = re.sub(r"\D", "", pnr or "")
    pnr_token = clean_pnr if len(clean_pnr) == 10 else "<10-digit-PNR>"

    is_connection_trouble = risk_band in (RiskBand.AT_RISK, RiskBand.HIGH_RISK, RiskBand.DEPARTED)
    if is_connection_trouble:
        rec_id = "14646_irctc"
        rec_reason = (
            f"Connection is {risk_band.value}: use IRCTC 14646 / TDR portal to protect your refund, "
            f"or dial 139 for platform/rerouting enquiry at {station_label}."
        )
    else:
        rec_id = "139_emergency"
        rec_reason = (
            f"Unified Indian Railways helpline 139 covers live assistance, coach/catering help, "
            f"and Press 1 medical/security near {station_label}."
        )

    spot_cmd = f"SPOT {clean_train}"
    ad_cmd = f"AD {clean_train} {clean_station}"
    pnr_cmd = f"PNR {pnr_token}"

    sms_commands = [
        OfflineSmsCommand(
            id="spot",
            label="Live Running Status (Offline SMS)",
            command_text=spot_cmd,
            sms_uri=f"sms:139?body={quote(spot_cmd)}",
            description=f"Send to 139 without internet to get live location for train {clean_train}.",
        ),
        OfflineSmsCommand(
            id="ad",
            label="Station Arrival/Departure (Offline SMS)",
            command_text=ad_cmd,
            sms_uri=f"sms:139?body={quote(ad_cmd)}",
            description=f"Check expected arrival/departure of {clean_train} at {station_label}.",
        ),
        OfflineSmsCommand(
            id="pnr",
            label="PNR & Berth Check (Offline SMS)",
            command_text=pnr_cmd,
            sms_uri=f"sms:139?body={quote(pnr_cmd)}",
            description="Replace <10-digit-PNR> if needed and send to 139 from any phone.",
        ),
    ]

    summary_lines = [
        f"Train: {clean_train}",
        f"Station / Hub: {station_label}",
    ]
    if risk_band is not None:
        summary_lines.append(f"Connection Status: {risk_band.value} (Rule 13(3) TDR / Assistance)")
    if len(clean_pnr) == 10:
        summary_lines.append(f"PNR: {clean_pnr}")
    summary_lines.append("Issue: Assistance requested via RailETA Winter Fog Advisor.")
    prefilled_summary = " | ".join(summary_lines)

    mailto_subject = quote(f"Railway Assistance / TDR Enquiry - Train {clean_train} ({clean_station})")
    mailto_body = quote(
        "Hello IRCTC / Railway Support,\n\n"
        f"Train Number: {clean_train}\n"
        f"Station: {station_label}\n"
        + (f"Connection Status: {risk_band.value}\n" if risk_band else "")
        + "\nPlease assist with TDR / train delay guidance.\n"
    )
    mailto_tdr_uri = f"mailto:{portals['irctc_tdr_email']}?subject={mailto_subject}&body={mailto_body}"

    spoken_script = (
        f"To contact Indian Railways for train {clean_train} near {station_label}, "
        f"dial 139. Press 1 for medical or security emergencies, Press 2 for train enquiry, "
        f"or Press star to talk directly to an executive. For missed connection refunds, call 14646."
    )

    return HelplineDirectoryResponse(
        recommended_channel_id=rec_id,
        recommended_reason=rec_reason,
        channels=channels,
        sms_commands=sms_commands,
        railmadad_url=portals["railmadad_url"],
        irctc_equery_url=portals["irctc_equery_url"],
        irctc_tdr_email=portals["irctc_tdr_email"],
        mailto_tdr_uri=mailto_tdr_uri,
        prefilled_complaint_summary=prefilled_summary,
        spoken_script=spoken_script,
    )


def dispatch_helpline_ticket(
    repo: JourneyRepository,
    req: HelplineRequestCreate,
    *,
    sns_publish=None,
) -> HelplineTicketResponse:
    """Create a non-PII helpline ticket in DynamoDB and notify operators via AWS SNS."""
    now_iso = normalize_utc_iso(datetime.now(timezone.utc))
    ticket_id = f"hlp_{uuid.uuid4().hex[:10]}"
    clean_train = req.train_id.strip().upper() if req.train_id and req.train_id.strip() else None
    clean_journey = req.journey_id.strip() if req.journey_id and req.journey_id.strip() else None
    clean_station = req.station_code.strip().upper() if req.station_code and req.station_code.strip() else None
    masked = mask_contact(req.contact_method, req.contact_value)

    if req.category == "EMERGENCY_139_ESCALATION":
        rec_action = "For urgent onboard medical/security help, also dial 139 and Press 1 (or 112) immediately."
    elif req.category == "MISSED_CONNECTION_TDR":
        rec_action = "Dial 14646 or file TDR on IRCTC within 3 hours of arrival (do not tap standard Cancel)."
    else:
        rec_action = "RailETA Helpdesk logged your ticket; you can also send SMS 'SPOT " + (clean_train or "12302") + "' to 139."

    dispatch_mode = "OPERATOR_QUEUE"
    if sns_publish is not None:
        subject = f"RailETA Helpline [{req.category}] {clean_train or 'GENERAL'}"[:100]
        msg = (
            f"Ticket: {ticket_id}\n"
            f"Category: {req.category}\n"
            f"Train: {clean_train or '-'}\n"
            f"Station: {clean_station or '-'}\n"
            f"Journey: {clean_journey or '-'}\n"
            f"Contact ({req.contact_method}): {masked}\n"
            f"Notes: {req.notes.strip() or 'None'}"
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
        "contact_method": req.contact_method,
        "contact_masked": masked,
        "train_id": clean_train,
        "journey_id": clean_journey,
        "station_code": clean_station,
        "notes": req.notes.strip(),
        "recommended_action": rec_action,
        "dispatch_mode": dispatch_mode,
        "operator_note": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    saved = repo.save_helpline_ticket(ticket_id, record)
    logger.info(
        "helpline_ticket_created ticket=%s category=%s method=%s dispatch=%s",
        ticket_id,
        req.category,
        req.contact_method,
        dispatch_mode,
    )
    return HelplineTicketResponse.model_validate(saved)
