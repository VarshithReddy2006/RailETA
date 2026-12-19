"""Common timestamp validators, health check, and error envelope schemas."""

from datetime import datetime, timezone
import re
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

TRAIN_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$"
STATION_CODE_PATTERN = r"^[A-Za-z0-9]{1,16}$"

_TRAIN_ID_RE = re.compile(TRAIN_ID_PATTERN)
_STATION_CODE_RE = re.compile(STATION_CODE_PATTERN)


def normalize_train_id(value: str) -> str:
    """Trim, uppercase, and validate a railway train identifier."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip().upper()
    if not _TRAIN_ID_RE.fullmatch(cleaned):
        raise ValueError(
            "train_id must be 1-32 alphanumeric characters (hyphens allowed after the first character)."
        )
    return cleaned


def normalize_station_code(value: str) -> str:
    """Trim, uppercase, and validate a railway station code."""
    if not isinstance(value, str):
        return value
    cleaned = value.strip().upper()
    if not _STATION_CODE_RE.fullmatch(cleaned):
        raise ValueError("station_code must be 1-16 alphanumeric characters.")
    return cleaned


def _to_utc(value: datetime) -> datetime:
    """Normalize a timezone-aware datetime to UTC."""
    return value.astimezone(timezone.utc)


# Requires timezone-aware ISO-8601 input (rejects naive timestamps) and normalizes to UTC.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]


class FrozenSchemaModel(BaseModel):
    """Base model enforcing strict field discipline across frozen D2 contracts."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class HealthResponse(FrozenSchemaModel):
    """Health check response for GET /health."""

    status: Literal["ok", "degraded"]
    version: str = Field(..., min_length=1)
    environment: str = Field(..., min_length=1)


class ErrorDetail(FrozenSchemaModel):
    """Structured API error detail."""

    code: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    request_id: str | None = None


class ErrorEnvelope(FrozenSchemaModel):
    """Standardized API error wrapper matching frontend ErrorEnvelope."""

    error: ErrorDetail
