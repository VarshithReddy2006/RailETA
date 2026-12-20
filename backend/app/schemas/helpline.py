"""Schemas for Context-Aware Official Railway Helpline & Operator Support Queue."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import Field, model_validator

from .common import FrozenSchemaModel, UtcDatetime
from .enums import RiskBand

HelplineCategory = Literal[
    "MISSED_CONNECTION_TDR",
    "EMERGENCY_139_ESCALATION",
    "FOG_DELAY_ASSISTANCE",
    "GENERAL_SUPPORT",
]
HelplineContactMethod = Literal["PHONE", "EMAIL"]
HelplineTicketStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_INDIAN_MOBILE_PATTERN = re.compile(r"^(?:\+91|91|0)?([6-9]\d{9})$")


class HelplineChannelItem(FrozenSchemaModel):
    id: str
    name: str
    number: str
    dial_uri: str
    alt_number: str | None = None
    email: str | None = None
    portal_url: str | None = None
    ivr_steps: list[str] = Field(default_factory=list)
    availability: str
    category: str
    description: str


class OfflineSmsCommand(FrozenSchemaModel):
    id: str
    label: str
    command_text: str
    sms_uri: str
    description: str


class HelplineDirectoryResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    recommended_channel_id: str
    recommended_reason: str
    channels: list[HelplineChannelItem]
    sms_commands: list[OfflineSmsCommand]
    railmadad_url: str
    irctc_equery_url: str
    irctc_tdr_email: str
    mailto_tdr_uri: str | None = None
    prefilled_complaint_summary: str
    spoken_script: str


class HelplineRequestCreate(FrozenSchemaModel):
    category: HelplineCategory
    contact_method: HelplineContactMethod
    contact_value: str = Field(..., min_length=5, max_length=254)
    train_id: str | None = Field(default=None, max_length=20)
    journey_id: str | None = Field(default=None, max_length=64)
    station_code: str | None = Field(default=None, max_length=16)
    notes: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def _validate_contact(self) -> "HelplineRequestCreate":
        raw = self.contact_value.strip()
        if self.contact_method == "EMAIL":
            if not _EMAIL_PATTERN.fullmatch(raw):
                raise ValueError("Provide a valid email address for EMAIL contact.")
        else:
            compact = re.sub(r"[\s\-()]", "", raw)
            if not _INDIAN_MOBILE_PATTERN.fullmatch(compact):
                raise ValueError("Provide a valid 10-digit Indian mobile number (e.g. +919876543210).")
        return self


class HelplineTicketResponse(FrozenSchemaModel):
    ticket_id: str
    status: HelplineTicketStatus
    category: HelplineCategory
    contact_method: HelplineContactMethod
    contact_masked: str
    train_id: str | None = None
    journey_id: str | None = None
    station_code: str | None = None
    notes: str = ""
    recommended_action: str
    dispatch_mode: Literal["SNS_OPERATOR_ALERT", "OPERATOR_QUEUE"]
    operator_note: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class HelplineTicketListResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    tickets: list[HelplineTicketResponse] = Field(default_factory=list)


class HelplineAdminUpdateRequest(FrozenSchemaModel):
    status: HelplineTicketStatus
    operator_note: str = Field(default="", max_length=400)


class HelplinePublicTrackQuery(FrozenSchemaModel):
    risk_band: RiskBand | None = None
    observed_at: datetime | None = None
