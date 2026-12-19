"""Shared fixtures: keep tests off real AWS and off shared process state."""

from __future__ import annotations

import pytest

from app.api import routes
from app.api.admin_routes import reset_admin_auth_rate_limit
from app.services.fleet_service import invalidate_fleet_cache


@pytest.fixture(autouse=True)
def isolate_persistence(monkeypatch: pytest.MonkeyPatch):
    """Never let a test reach a real DynamoDB table or leak local fallback rows."""
    for name in (
        "DYNAMODB_TABLE",
        "DYNAMODB_TABLE_NAME",
        "SNS_TOPIC_ARN",
        "SNS_ALERTS_TOPIC_ARN",
        "AWS_LAMBDA_FUNCTION_NAME",
        "ADMIN_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "local")
    routes._REPO_CACHE.clear()
    routes._SNS_CLIENT_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()
    invalidate_fleet_cache()
    reset_admin_auth_rate_limit()
    yield
    routes._REPO_CACHE.clear()
    routes._SNS_CLIENT_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()
    invalidate_fleet_cache()
    reset_admin_auth_rate_limit()
