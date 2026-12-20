"""Voice agent response schema for POST /v1/voice/query."""
from typing import Literal

from pydantic import Field

from .common import FrozenSchemaModel

VoiceIntentName = Literal[
    "train_status",
    "train_delay",
    "connection_risk",
    "alternatives",
    "catch_up",
    "unknown",
]


class VoiceQueryResponse(FrozenSchemaModel):
    """Result of one spoken query: what was heard, the answer, and optional speech audio."""

    transcript: str
    language_code: str | None = None
    intent: VoiceIntentName
    answer_text: str = Field(..., min_length=1)
    audio_base64: str | None = None
    audio_mime_type: str | None = None
    journey_id: str | None = None
    train_id: str | None = None
    data_source: str | None = Field(
        default=None, description="Provenance of the facts used: LIVE, HISTORICAL or SIMULATED."
    )
    awaiting: Literal["missed_station"] | None = Field(
        default=None,
        description="Optional follow-up slot the assistant is asking the passenger to provide next.",
    )
    warnings: list[str] = Field(default_factory=list)
