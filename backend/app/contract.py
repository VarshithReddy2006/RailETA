"""Load the frozen OpenAPI examples for the Day 1 plan stub.

The canonical file is ``contracts/openapi_examples.json`` at the repo root.
``sam build`` / packaging ships only ``backend/`` (see ``infra/template.yaml`` CodeUri),
so an identical copy lives at ``backend/contracts/openapi_examples.json``.
When both files exist they must match byte for byte. Lambda uses the copy.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from app.schemas import JourneyPlanRequest, JourneyPlanResponse

_REQ_KEY = "journey_plan_request_at_risk"
_RESP_KEY = "journey_plan_response_at_risk"


def contract_paths() -> tuple[Path, Path]:
    """Return ``(repo canonical, backend package copy)``."""
    backend_dir = Path(__file__).resolve().parents[1]
    repo_root = backend_dir.parent
    return (
        repo_root / "contracts" / "openapi_examples.json",
        backend_dir / "contracts" / "openapi_examples.json",
    )


def _read_json(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not read the frozen OpenAPI examples") from exc
    if not isinstance(document, dict):
        raise RuntimeError("Frozen OpenAPI examples must be a JSON object")
    return document


def _resolve_contract_file() -> Path:
    override = os.environ.get("RAILETA_CONTRACTS_FILE", "").strip()
    if override:
        path = Path(override)
        if not path.is_file():
            raise RuntimeError("RAILETA_CONTRACTS_FILE is not a file")
        return path

    canonical, packaged = contract_paths()
    canonical_ok = canonical.is_file()
    packaged_ok = packaged.is_file()
    if canonical_ok and packaged_ok and canonical.read_bytes() != packaged.read_bytes():
        raise RuntimeError(
            "backend/contracts/openapi_examples.json does not match contracts/openapi_examples.json"
        )
    if canonical_ok:
        return canonical
    if packaged_ok:
        return packaged
    raise RuntimeError("contracts/openapi_examples.json was not found")


@lru_cache(maxsize=1)
def load_openapi_examples() -> dict:
    document = _read_json(_resolve_contract_file())
    request = document.get(_REQ_KEY)
    response = document.get(_RESP_KEY)
    if not isinstance(request, dict) or not isinstance(response, dict):
        raise RuntimeError("Frozen plan request and response examples are missing")
    JourneyPlanRequest.model_validate(request)
    JourneyPlanResponse.model_validate(response)
    return document


def plan_example_response() -> dict:
    """Return the frozen ``POST /v1/journeys/plan`` response object."""
    response = load_openapi_examples()[_RESP_KEY]
    return json.loads(json.dumps(response))
