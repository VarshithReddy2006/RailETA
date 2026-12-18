"""Stubbed public routes for Day 1.

``POST /v1/journeys/plan`` validates the frozen request schema and returns the
frozen example payload. It does not calculate a prediction and does not write
to DynamoDB.
"""

from __future__ import annotations

import copy

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.contract import plan_example_response
from app.schemas import JourneyPlanRequest, JourneyPlanResponse

router = APIRouter()
_PLAN_RESPONSE = plan_example_response()


@router.post("/v1/journeys/plan", response_model=JourneyPlanResponse)
def plan_journey(body: JourneyPlanRequest) -> JSONResponse:
    """Validate ``body`` against the frozen schema and return the frozen example.

    The stub does not use the field values. Validation still rejects a body
    that does not match ``JourneyPlanRequest``.
    """
    return JSONResponse(status_code=200, content=copy.deepcopy(_PLAN_RESPONSE))
