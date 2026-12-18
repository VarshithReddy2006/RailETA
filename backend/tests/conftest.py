"""Shared fixtures: keep tests off real AWS and off shared process state."""

from __future__ import annotations

import pytest

from app.api import routes


@pytest.fixture(autouse=True)
def isolate_persistence(monkeypatch: pytest.MonkeyPatch):
    """Never let a test reach a real DynamoDB table or leak local fallback rows."""
    for name in (
        "DYNAMODB_TABLE",
        "DYNAMODB_TABLE_NAME",
        "SNS_TOPIC_ARN",
        "SNS_ALERTS_TOPIC_ARN",
        "AWS_LAMBDA_FUNCTION_NAME",
    ):
        monkeypatch.delenv(name, raising=False)
    routes._REPO_CACHE.clear()
    routes._SNS_CLIENT_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()
    yield
    routes._REPO_CACHE.clear()
    routes._SNS_CLIENT_CACHE.clear()
    routes._LOCAL_FALLBACK_TABLE.clear()