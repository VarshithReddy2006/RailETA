"""Common timestamp validators, health check, and error envelope schemas."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field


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
