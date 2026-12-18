"""Public FastAPI routes for RAILETA (B7: wired to DynamoDB & domain services).

Note: Until Shashank's ML predictor/propagation modules arrive in B9 (D5),
``/v1/journeys/plan`` and ``/v1/journeys/{journey_id}/simulate`` use a
deterministic stubbed baseline propagation helper while calling Trishank's
real data_provider, scenario_adapter, connection_risk, and alternatives services.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import math
import os
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError

from app.db import JourneyRepository
from app.schemas import (
    ArrivalQuantiles,
    ConnectionAssessment,
    ConnectionInput,
    ExplanationDriver,
    JourneyPlanRequest,
    JourneyPlanResponse,
    PredictionMethod,
    SimulateRequest,
    SourceProvenance,
    StationPropagation,
    TrainUpdatesResponse,
    TransferConfigResponse,
)
from app.services.data_provider import load_sample_updates
from app.services import (
    AlternativesError,
    ConnectionRiskError,
    DataProviderError,
    RecordValidationError,
    RouteNotFoundError,
    ScenarioError,
    apply_scenario,
    evaluate_connection_risk,
    get_alternatives,
    get_route_for_journey,
    get_station_transfer_config,
    get_train_updates,
)

router = APIRouter()

_SIMULATED_TTL_SECONDS = 86400
_STUB_MODEL_VERSION = "stub-baseline-v0.1"
_VALID_PREDICTOR_MODES = frozenset({"BASELINE", "LIGHTGBM"})


def predictor_mode() -> str:
    """Return configured predictor mode (``BASELINE`` or ``LIGHTGBM``)."""
    raw = os.environ.get("PREDICTOR_MODE", "BASELINE").strip().upper() or "BASELINE"
    if raw not in _VALID_PREDICTOR_MODES:
        raise RuntimeError(
            f"Invalid PREDICTOR_MODE {raw!r}; expected BASELINE or LIGHTGBM."
        )
    return raw


def _resolve_effective_predictor_mode() -> tuple[str, list[str]]:
    """Safely fall back to BASELINE if LIGHTGBM is requested without the package."""
    requested = predictor_mode()
    if requested == "LIGHTGBM" and importlib.util.find_spec("lightgbm") is None:
        return "BASELINE", ["LIGHTGBM_UNAVAILABLE_FALLBACK"]
    return requested, []


class _LocalInMemoryTable:
    """Process-local fallback table used only when DYNAMODB_TABLE is unset locally."""

    name = "local-in-memory-journeys"

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], dict[str, Any]] = {}

    @staticmethod
    def _clone(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: _LocalInMemoryTable._clone(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_LocalInMemoryTable._clone(v) for v in value]
        if isinstance(value, Decimal):
            return Decimal(str(value))
        return value

    def put_item(self, *, Item: dict[str, Any]) -> dict[str, Any]:
        copied = self._clone(Item)
        self._items[(copied["PK"], copied["SK"])] = copied
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def query(
        self,
        *,
        KeyConditionExpression: Any,
        ConsistentRead: bool = False,
        ExclusiveStartKey: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        del ConsistentRead, ExclusiveStartKey
        pk_value = KeyConditionExpression._values[1]
        matched = [
            self._clone(item)
            for (pk, _sk), item in sorted(self._items.items(), key=lambda entry: entry[0][1])
            if pk == pk_value
        ]
        return {"Items": matched, "Count": len(matched)}


_LOCAL_FALLBACK_TABLE = _LocalInMemoryTable()
_REPO_CACHE: dict[str, JourneyRepository] = {}


def get_journey_repository() -> JourneyRepository:
    """Resolve DynamoDB repository from env, or local in-memory fallback outside AWS."""
    table_name = (
        os.environ.get("DYNAMODB_TABLE", "").strip()
        or os.environ.get("DYNAMODB_TABLE_NAME", "").strip()
    )
    if table_name:
        repo = _REPO_CACHE.get(table_name)
        if repo is None:
            repo = JourneyRepository(table_name=table_name)
            _REPO_CACHE[table_name] = repo
        return repo

    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
        raise RuntimeError("DYNAMODB_TABLE environment variable is required in AWS Lambda.")

    return JourneyRepository(table=_LOCAL_FALLBACK_TABLE)


def _http_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _load_updates_for_route(
    train_id: str,
    *,
    freshness_threshold_minutes: int | None = None,
) -> TrainUpdatesResponse:
    try:
        return get_train_updates(
            train_id,
            freshness_threshold_minutes=freshness_threshold_minutes,
        )
    except RecordValidationError as exc:
        if "later than retrieved_at" not in str(exc):
            raise
        clean_train = train_id.strip().upper()
        fixture_times = [
            u.retrieved_at for u in load_sample_updates() if u.train_id == clean_train
        ]
        if not fixture_times:
            raise
        return get_train_updates(
            train_id,
            retrieved_at=max(fixture_times),
            freshness_threshold_minutes=freshness_threshold_minutes,
        )


def _stub_baseline_forecast(
    *,
    route: dict[str, Any],
    initial_delay_minutes: int,
    disruption_factor: float,
    provenance: SourceProvenance,
    warnings: list[str],
    connection_input: ConnectionInput | None,
) -> tuple[ArrivalQuantiles, list[StationPropagation], ConnectionAssessment | None, list[Any], list[ExplanationDriver]]:
    """Stubbed baseline propagation and quantile generator until B9 (D5 ML merge)."""
    stops = route["stops"]
    sections: list[StationPropagation] = []
    cumulative_extra_delay = 0.0
    total_runtime = 0

    for idx, stop in enumerate(stops):
        runtime = int(stop.get("section_runtime_minutes") or 0)
        total_runtime += runtime
        is_fog = bool(stop.get("is_fog_corridor"))
        if idx > 0 and disruption_factor > 1.0:
            fog_multiplier = 1.0 if is_fog else 0.5
            cumulative_extra_delay += runtime * (disruption_factor - 1.0) * 0.25 * fog_multiplier
        elif idx > 0 and disruption_factor < 1.0:
            cumulative_extra_delay -= runtime * (1.0 - disruption_factor) * 0.1

        delay_p50 = max(-15, round(initial_delay_minutes + cumulative_extra_delay))
        spread_down = max(4, round(4 + total_runtime * 0.02))
        spread_up = max(7, round(7 + total_runtime * 0.04 * max(1.0, disruption_factor)))

        scheduled_arr: datetime = stop["scheduled_arrival"]
        predicted_p50 = scheduled_arr + timedelta(minutes=delay_p50)
        predicted_p10 = min(predicted_p50, scheduled_arr + timedelta(minutes=delay_p50 - spread_down))
        predicted_p90 = max(predicted_p50, scheduled_arr + timedelta(minutes=delay_p50 + spread_up))

        sections.append(
            StationPropagation(
                station_code=stop["station_code"],
                station_name=stop["station_name"],
                scheduled_arrival=scheduled_arr,
                predicted_p10=predicted_p10,
                predicted_p50=predicted_p50,
                predicted_p90=predicted_p90,
                dwell_minutes=int(stop.get("dwell_minutes") or 0),
                delay_minutes_p50=delay_p50,
                is_disrupted=bool(idx > 0 and disruption_factor > 1.0 and is_fog),
                lat=stop.get("lat"),
                lng=stop.get("lng"),
                is_major_stop=stop.get("is_major_stop"),
            )
        )

    final_stop = sections[-1]
    arrival = ArrivalQuantiles(
        scheduled_at=final_stop.scheduled_arrival,
        p10=final_stop.predicted_p10,
        p50=final_stop.predicted_p50,
        p90=final_stop.predicted_p90,
    )

    connection_assessment: ConnectionAssessment | None = None
    alternatives = []
    if connection_input is not None:
        connection_assessment = evaluate_connection_risk(
            arrival=arrival,
            departure_at=connection_input.departure_at,
            minimum_transfer_minutes=connection_input.minimum_transfer_minutes,
            transfer_source=connection_input.transfer_source,
        )
        alternatives = get_alternatives(
            arrival=arrival,
            destination_station=route["destination_station"],
            minimum_transfer_minutes=connection_input.minimum_transfer_minutes,
            anchor_date=connection_input.departure_at.astimezone(timezone.utc).date(),
            exclude_train_id=route["train_id"],
        )

    drivers = [
        ExplanationDriver(
            factor="Initial Delay Anchor",
            impact_label=f"+{initial_delay_minutes} min" if initial_delay_minutes >= 0 else f"{initial_delay_minutes} min",
            description=f"Anchored to {provenance.type.value.lower()} delay input of {initial_delay_minutes} minutes.",
        ),
        ExplanationDriver(
            factor="Data Provenance Notice",
            impact_label=provenance.type.value,
            description=(
                "Forecast uses stubbed baseline propagation from simulated scenario inputs."
                if provenance.type.value == "SIMULATED"
                else f"Forecast uses {provenance.type.value.lower()} updates ({provenance.freshness.value})."
            ),
        ),
    ]
    if not math.isclose(disruption_factor, 1.0, rel_tol=1e-6):
        extra_min = round(cumulative_extra_delay)
        drivers.insert(
            1,
            ExplanationDriver(
                factor="Corridor Disruption Factor",
                impact_label=f"{extra_min:+d} min",
                description=f"Disruption multiplier {disruption_factor:.2f}x adjusted downstream section runtimes.",
            ),
        )

    return arrival, sections, connection_assessment, alternatives, drivers


def _build_plan_response(
    *,
    journey_id: str,
    train_id: str,
    origin_station: str,
    destination_station: str,
    journey_date: date,
    connection_input: ConnectionInput | None,
    scenario_mode: str,
    preset_id: Any,
    initial_delay_minutes: int | None,
    disruption_factor: float | None,
    simulate_stale: bool,
) -> tuple[JourneyPlanResponse, bool]:
    route = get_route_for_journey(train_id, origin_station, destination_station, journey_date)
    first_station = route["stops"][0]["station_code"]

    if scenario_mode == "LIVE":
        updates_resp = _load_updates_for_route(train_id)
        if updates_resp.updates:
            latest = max(updates_resp.updates, key=lambda u: u.observed_at)
            effective_delay = latest.delay_minutes
            warnings: list[str] = []
            if updates_resp.freshness_status.value == "STALE":
                warnings.append("STALE_OBSERVATION")
        else:
            effective_delay = 0
            warnings = ["NO_LIVE_UPDATES_FALLBACK"]

        provenance = SourceProvenance(
            type=updates_resp.source_type,
            name=updates_resp.source_name,
            observed_at=(
                max(updates_resp.updates, key=lambda u: u.observed_at).observed_at
                if updates_resp.updates
                else None
            ),
            retrieved_at=updates_resp.retrieved_at,
            freshness=updates_resp.freshness_status,
            age_minutes=(
                round(
                    (
                        updates_resp.retrieved_at
                        - max(updates_resp.updates, key=lambda u: u.observed_at).observed_at
                    ).total_seconds()
                    / 60.0,
                    2,
                )
                if updates_resp.updates
                else None
            ),
        )
        effective_disruption = 1.0
        is_simulated = False
    else:
        applied = apply_scenario(
            train_id=route["train_id"],
            delay_minutes=initial_delay_minutes,
            disruption_factor=disruption_factor,
            preset_id=preset_id,
            station_code=first_station,
            origin_station=route["origin_station"],
            destination_station=route["destination_station"],
            journey_date=journey_date,
            simulate_stale=simulate_stale,
        )
        effective_delay = applied.initial_delay_minutes
        effective_disruption = applied.disruption_factor
        provenance = applied.provenance
        warnings = list(applied.warnings)
        is_simulated = True

    _, mode_warnings = _resolve_effective_predictor_mode()
    warnings.extend(mode_warnings)

    arrival, sections, connection_assessment, alternatives, drivers = _stub_baseline_forecast(
        route=route,
        initial_delay_minutes=effective_delay,
        disruption_factor=effective_disruption,
        provenance=provenance,
        warnings=warnings,
        connection_input=connection_input,
    )

    response = JourneyPlanResponse(
        journey_id=journey_id,
        train_id=route["train_id"],
        origin_station=route["origin_station"],
        destination_station=route["destination_station"],
        journey_date=journey_date,
        status="PREDICTED",
        source=provenance,
        arrival=arrival,
        sections=sections,
        connection=connection_assessment,
        alternatives=alternatives,
        drivers=drivers,
        method=PredictionMethod.BASELINE,
        model_version=_STUB_MODEL_VERSION,
        warnings=_dedupe(warnings),
    )
    return response, is_simulated


@router.post("/v1/journeys/plan", response_model=JourneyPlanResponse)
def plan_journey(
    body: JourneyPlanRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> JourneyPlanResponse:
    """Create a journey, compute baseline arrival quantiles + risk, and persist to DynamoDB."""
    journey_id = f"jr_{uuid.uuid4().hex[:12]}"
    scenario = body.scenario

    if scenario is None:
        scenario_mode = "SIMULATED"
        preset_id = None
        delay_arg: int | None = 0
        disruption_arg: float | None = 1.0
        simulate_stale = False
    else:
        scenario_mode = scenario.mode
        preset_id = scenario.preset_id
        delay_arg = (
            scenario.initial_delay_minutes
            if (preset_id is None or "initial_delay_minutes" in scenario.model_fields_set)
            else None
        )
        disruption_arg = (
            scenario.disruption_factor
            if (preset_id is None or "disruption_factor" in scenario.model_fields_set)
            else None
        )
        simulate_stale = scenario.simulate_stale

    try:
        response, is_simulated = _build_plan_response(
            journey_id=journey_id,
            train_id=body.train_id,
            origin_station=body.origin_station,
            destination_station=body.destination_station,
            journey_date=body.journey_date,
            connection_input=body.connection,
            scenario_mode=scenario_mode,
            preset_id=preset_id,
            initial_delay_minutes=delay_arg,
            disruption_factor=disruption_arg,
            simulate_stale=simulate_stale,
        )
    except RouteNotFoundError as exc:
        raise _http_error(404, "ROUTE_NOT_FOUND", str(exc)) from exc
    except (
        RecordValidationError,
        ScenarioError,
        ConnectionRiskError,
        AlternativesError,
        DataProviderError,
    ) as exc:
        raise _http_error(422, "INVALID_JOURNEY_REQUEST", str(exc)) from exc

    ttl_seconds = _SIMULATED_TTL_SECONDS if is_simulated else None
    repo.save_journey(
        journey_id,
        body,
        ttl_seconds=ttl_seconds,
        is_simulated=is_simulated,
    )
    repo.save_prediction_run(
        journey_id,
        response.source.retrieved_at,
        response,
        ttl_seconds=ttl_seconds,
        is_simulated=is_simulated,
    )
    return response


@router.get("/v1/journeys/{journey_id}", response_model=JourneyPlanResponse)
def get_journey(
    journey_id: str,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> JourneyPlanResponse:
    """Load the latest persisted prediction for a journey from DynamoDB."""
    try:
        record = repo.get_journey(journey_id)
    except ValueError as exc:
        raise _http_error(422, "INVALID_JOURNEY_ID", str(exc)) from exc

    if record is None or record.get("latest_prediction") is None:
        raise _http_error(404, "JOURNEY_NOT_FOUND", f"Journey '{journey_id}' was not found.")

    latest_payload = record["latest_prediction"].get("payload")
    try:
        return JourneyPlanResponse.model_validate(latest_payload)
    except ValidationError as exc:
        raise _http_error(500, "CORRUPT_JOURNEY_RECORD", "Stored journey prediction is invalid.") from exc


@router.post("/v1/journeys/{journey_id}/simulate", response_model=JourneyPlanResponse)
def simulate_journey(
    journey_id: str,
    body: SimulateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> JourneyPlanResponse:
    """Re-run an existing journey under a simulated delay/fog scenario and persist it."""
    try:
        record = repo.get_journey(journey_id)
    except ValueError as exc:
        raise _http_error(422, "INVALID_JOURNEY_ID", str(exc)) from exc

    if record is None or record.get("meta") is None:
        raise _http_error(404, "JOURNEY_NOT_FOUND", f"Journey '{journey_id}' was not found.")

    meta_payload = record["meta"].get("payload") or {}
    try:
        saved_req = JourneyPlanRequest.model_validate(meta_payload)
    except ValidationError as exc:
        raise _http_error(500, "CORRUPT_JOURNEY_RECORD", "Stored journey metadata is invalid.") from exc

    try:
        response, _ = _build_plan_response(
            journey_id=record["journey_id"],
            train_id=saved_req.train_id,
            origin_station=saved_req.origin_station,
            destination_station=saved_req.destination_station,
            journey_date=saved_req.journey_date,
            connection_input=saved_req.connection,
            scenario_mode="SIMULATED",
            preset_id=body.preset_id,
            initial_delay_minutes=body.delay_minutes,
            disruption_factor=body.disruption_factor,
            simulate_stale=body.simulate_stale,
        )
    except RouteNotFoundError as exc:
        raise _http_error(404, "ROUTE_NOT_FOUND", str(exc)) from exc
    except (
        RecordValidationError,
        ScenarioError,
        ConnectionRiskError,
        AlternativesError,
        DataProviderError,
    ) as exc:
        raise _http_error(422, "INVALID_SIMULATION_REQUEST", str(exc)) from exc

    repo.save_prediction_run(
        record["journey_id"],
        response.source.retrieved_at,
        response,
        ttl_seconds=_SIMULATED_TTL_SECONDS,
        is_simulated=True,
    )
    return response


@router.get("/v1/trains/{train_id}/updates", response_model=TrainUpdatesResponse)
def read_train_updates(
    train_id: str,
    freshness_threshold_minutes: int | None = Query(default=None, gt=0, le=1440),
) -> TrainUpdatesResponse:
    """Return normalized updates and provenance metadata for a train."""
    try:
        return _load_updates_for_route(
            train_id,
            freshness_threshold_minutes=freshness_threshold_minutes,
        )
    except (RecordValidationError, DataProviderError) as exc:
        raise _http_error(422, "INVALID_TRAIN_QUERY", str(exc)) from exc


@router.get(
    "/v1/stations/{station_code}/transfer-config",
    response_model=TransferConfigResponse,
)
def read_station_transfer_config(
    station_code: str,
    user_fallback_minutes: int = Query(default=25, ge=0, le=360),
) -> TransferConfigResponse:
    """Return validated station transfer config or an honest USER_CONFIGURED fallback."""
    try:
        return get_station_transfer_config(
            station_code,
            user_fallback_minutes=user_fallback_minutes,
        )
    except (RecordValidationError, DataProviderError) as exc:
        raise _http_error(422, "INVALID_STATION_CODE", str(exc)) from exc
