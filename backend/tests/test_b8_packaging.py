"""B8: Packaging, PREDICTOR_MODE flag, and fixture bundle tests."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app.api.routes import _resolve_effective_predictor_mode, predictor_mode
from app.contract import load_openapi_examples
from app.main import app
from app.schemas import JourneyPlanResponse

_EXAMPLES = load_openapi_examples()


def test_predictor_mode_defaults_to_baseline_and_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PREDICTOR_MODE", raising=False)
    assert predictor_mode() == "BASELINE"

    monkeypatch.setenv("PREDICTOR_MODE", "lightgbm")
    assert predictor_mode() == "LIGHTGBM"

    monkeypatch.setenv("PREDICTOR_MODE", "invalid_mode")
    with pytest.raises(RuntimeError, match="PREDICTOR_MODE"):
        predictor_mode()


def test_lightgbm_mode_falls_back_safely_when_package_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PREDICTOR_MODE", "LIGHTGBM")
    monkeypatch.setattr("app.api.routes.importlib.util.find_spec", lambda _name: None)

    effective, warnings = _resolve_effective_predictor_mode()
    assert effective == "BASELINE"
    assert warnings == ["LIGHTGBM_UNAVAILABLE_FALLBACK"]

    client = TestClient(app)
    resp = client.post("/v1/journeys/plan", json=_EXAMPLES["journey_plan_request_at_risk"])
    assert resp.status_code == 200
    parsed = JourneyPlanResponse.model_validate(resp.json())
    assert parsed.method.value == "BASELINE"
    assert "LIGHTGBM_UNAVAILABLE_FALLBACK" in parsed.warnings
