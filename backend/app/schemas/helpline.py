"""Schemas for Official Railway Helpline & Zero-PII Operator Assistance Queue."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import FrozenSchemaModel, UtcDatetime

HelplineCategory = Literal[
    "MISSED_CONNECTION_TDR",
    "FOG_DELAY_ASSISTANCE",
    "GENERAL_SUPPORT",
    "EMERGENCY_139_ESCALATION",
]
HelplineTicketStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]
HelplineDispatchMode = Literal["SNS_OPERATOR_ALERT", "OPERATOR_QUEUE"]


class HelplineChannelItem(FrozenSchemaModel):
    id: str
    name: str
    number: str
    dial_uri: str
    email: str | None = None
    portal_url: str | None = None
    ivr_steps: list[str] = Field(default_factory=list)
    availability: str
    category: str
    description: str
    last_verified: str
    source_url: str


class OfflineSmsCommand(FrozenSchemaModel):
    id: str
    label: str
    command_text: str
    sms_uri: str
    description: str


class HelplineDirectoryResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    has_journey_context: bool = False
    resolved_std_code: str | None = None
    recommended_channel_id: str
    recommended_reason: str
    channels: list[HelplineChannelItem]
    sms_commands: list[OfflineSmsCommand]
    railmadad_url: str
    irctc_equery_url: str
    irctc_tdr_email: str
    refund_rules_url: str
    mailto_tdr_uri: str | None = None
    prefilled_complaint_summary: str
    spoken_script: str


class HelplineRequestCreate(FrozenSchemaModel):
    """Anonymous issue/assistance submission (zero contact PII; direct 139/112 for emergencies)."""

    category: HelplineCategory
    train_id: str | None = Field(default=None, max_length=20)
    journey_id: str | None = Field(default=None, max_length=64)
    station_code: str | None = Field(default=None, max_length=16)
    notes: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def _reject_direct_emergency(self) -> "HelplineRequestCreate":
        if self.category == "EMERGENCY_139_ESCALATION":
            raise ValueError(
                "For urgent medical or security emergencies, dial 139 (Press 1) or 112 directly instead of submitting a web ticket."
            )
        return self


class HelplineTicketPublicResponse(FrozenSchemaModel):
    """Public passenger-facing ticket payload (excludes internal operator/dispatch fields)."""

    ticket_id: str
    status: HelplineTicketStatus
    category: HelplineCategory
    train_id: str | None = None
    journey_id: str | None = None
    station_code: str | None = None
    notes: str = ""
    recommended_action: str
    operator_note: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class HelplineTicketCreateResponse(HelplineTicketPublicResponse):
    """Returned once on POST /v1/helpline/requests with the single-view ownership token."""

    access_token: str = Field(..., min_length=16)


class HelplineTicketAdminResponse(HelplineTicketPublicResponse):
    """Operator-facing ticket payload including internal SNS/queue dispatch mode."""

    dispatch_mode: HelplineDispatchMode


class HelplineTicketListResponse(FrozenSchemaModel):
    status: Literal["OK"] = "OK"
    tickets: list[HelplineTicketAdminResponse] = Field(default_factory=list)
    next_cursor: str | None = None
    total_matching: int = 0


class HelplineAdminUpdateRequest(FrozenSchemaModel):
    status: HelplineTicketStatus
    operator_note: str = Field(default="", max_length=400)
