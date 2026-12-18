"""Shared fixtures: keep tests off real AWS and off shared process state."""

from __future__ import annotations

import pytest

from app.api import routes
from app.services.fleet_service import invalidate_fleet_cache


@pytest.fixture(autouse=True)
def isolate_persistence(monkeypatch: pytest.MonkeyPatch):
    """Never let a test reach a real DynamoDB table or leak local fallback rows."""
    for name in (
        "DYNAMODB_TABLE",
        "DYNAMODB_TABLE_NAME",
        "AWS_LAMBDA_FUNCTION_NAME",
        "ADMIN_API_KEY",
        "APP_ENV",
    ):
        monkeypatch.delenv(name, raising=False)
    routes._REPO_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()
    invalidate_fleet_cache()
    yield
    routes._REPO_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()
    invalidate_fleet_cache()