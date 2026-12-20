"""Public FastAPI routes for RAILETA (B9: integrated with ML/propagation & domain services)."""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import hmac
import logging
import os
import statistics
from typing import Annotated, Any, Callable, Literal
import importlib.util
import uuid

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import ValidationError

from app.db import JourneyRepository, mask_email
from app.db.memory_table import InMemoryTable
from app.schemas import (
    AlertStatus,
    AlertSubscriptionRequest,
    AlertSubscriptionResponse,
    CanonicalUpdate,
    ConnectionAssessment,
    ConnectionInput,
    FreshnessStatus,
    JourneyPlanRequest,
    JourneyPlanResponse,
    ScenarioPresetId,
    SimulateRequest,
    SourceProvenance,
    SourceType,
    TrainUpdatesResponse,
    TransferConfigResponse,
)
from app.schemas.common import STATION_CODE_PATTERN, TRAIN_ID_PATTERN
from app.services import (
    AlertLogicError,
    AlternativesError,
    ConnectionRiskError,
    DataProviderError,
    PropagationError,
    RecordValidationError,
    RouteNotFoundError,
    ScenarioError,
    apply_scenario,
    evaluate_and_format_alert,
    evaluate_connection_risk,
    generate_explanation,
    get_alternatives,
    get_route_for_journey,
    get_station_transfer_config,
    get_train_updates,
    propagate_route,
)
from app.services.congestion_service import get_route_fog_congestion_cascade
from app.services.data_provider import (
    TimestampOrderError,
    compute_source_provenance,
    load_sample_updates,
    normalize_update,
)
from app.services.fleet_service import get_active_weather_with_source, resolve_custom_fleet_route
from app.services.geo_weather_service import resolve_route_geo_weather
from app.services.schedule_engine import resolve_live_schedule_anchor
from app.services.space_time_weather import RouteSpaceTimeEvaluation, evaluate_route_crossing_weather

router = APIRouter()
logger = logging.getLogger("raileta")

# Bounded, '#'-free ids. Format stays loose so unknown ids return 404, not 422.
JourneyId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
TrainId = Annotated[str, Path(pattern=TRAIN_ID_PATTERN)]
StationCode = Annotated[str, Path(pattern=STATION_CODE_PATTERN)]

_SIMULATED_TTL_SECONDS = 86400
_VALID_PREDICTOR_MODES = frozenset({"BASELINE", "LIGHTGBM"})


def predictor_mode() -> str:
    """Return configured predictor mode (``BASELINE`` or ``LIGHTGBM``)."""
    raw = os.environ.get("PREDICTOR_MODE", "BASELINE").strip().upper() or "BASELINE"
    if raw not in _VALID_PREDICTOR_MODES:
        raise RuntimeError(
            f"Invalid PREDICTOR_MODE {raw!r}; expected BASELINE or LIGHTGBM."
        )
    return raw


def validate_runtime_config() -> None:
    """Fail at cold start, not on every request, when the environment is unusable."""
    predictor_mode()
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip() and not (
        os.environ.get("DYNAMODB_TABLE", "").strip()
        or os.environ.get("DYNAMODB_TABLE_NAME", "").strip()
    ):
        raise RuntimeError("DYNAMODB_TABLE environment variable is required in AWS Lambda.")


def _resolve_effective_predictor_mode() -> tuple[str, list[str]]:
    """Safely fall back to BASELINE if LIGHTGBM is requested without the package."""
    requested = predictor_mode()
    if requested == "LIGHTGBM" and importlib.util.find_spec("lightgbm") is None:
        return "BASELINE", ["LIGHTGBM_UNAVAILABLE_FALLBACK"]
    return requested, []


_LOCAL_FALLBACK_TABLE = InMemoryTable()
_REPO_CACHE: dict[str, JourneyRepository] = {}
_SNS_CLIENT_CACHE: dict[str, Any] = {}


def sns_topic_arn() -> str:
    """Return configured SNS topic ARN from ``SNS_TOPIC_ARN`` or ``SNS_ALERTS_TOPIC_ARN``."""
    return (
        os.environ.get("SNS_TOPIC_ARN", "").strip()
        or os.environ.get("SNS_ALERTS_TOPIC_ARN", "").strip()
    )


SnsPublishFn = Callable[[str, str], dict[str, Any] | None]


def get_sns_publisher() -> SnsPublishFn | None:
    """Return an SNS publish callable when ``SNS_TOPIC_ARN`` is configured, else ``None``."""
    topic_arn = sns_topic_arn()
    if not topic_arn:
        if os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip():
            raise RuntimeError("SNS_TOPIC_ARN environment variable is required in AWS Lambda.")
        return None

    client = _SNS_CLIENT_CACHE.get("default")
    if client is None:
        client = boto3.client("sns")
        _SNS_CLIENT_CACHE["default"] = client

    def _publish(subject: str, message: str) -> dict[str, Any]:
        return client.publish(TopicArn=topic_arn, Subject=subject, Message=message)

    return _publish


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
    except TimestampOrderError:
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


def _apply_crossing_weather_to_route(
    route: dict[str, Any],
    st_eval: RouteSpaceTimeEvaluation,
) -> dict[str, Any]:
    """Sync live crossing-hour fog flags into route stops/sections for ML propagation."""
    fog_by_code = {c.station_code.upper(): c.fog_level != "CLEAR" for c in st_eval.per_stop}
    updated_stops = [
        {
            **stop,
            "is_fog_corridor": fog_by_code.get(
                str(stop.get("station_code", "")).upper(),
                bool(stop.get("is_fog_corridor", False)),
            ),
        }
        for stop in route.get("stops", [])
    ]
    updated_sections = []
    for sec in route.get("sections", []):
        from_fog = fog_by_code.get(str(sec.get("from_station", "")).upper(), False)
        to_fog = fog_by_code.get(str(sec.get("to_station", "")).upper(), False)
        updated_sections.append(
            {
                **sec,
                "is_fog_corridor": bool(from_fog or to_fog),
            }
        )
    return {
        **route,
        "stops": updated_stops,
        "sections": updated_sections,
    }


_SINGLE_REPORT_DELAY_CAP_MIN = 120
_UNKNOWN_REPORTER = "unknown"
_DEFAULT_REPORTER_SALT = "raileta-checkin-reporter-v1"


def reporter_fingerprint(client_ip: str) -> str:
    """Return a keyed, truncated hash of the caller IP so check-ins can be de-duplicated per reporter.

    The raw IP is never stored. ``CHECKIN_REPORTER_SALT`` should be set in deployed environments
    (the SAM template uses the stack ID) so stored fingerprints cannot be reversed by hashing
    the IPv4 space.
    """
    salt = os.environ.get("CHECKIN_REPORTER_SALT", "").strip() or _DEFAULT_REPORTER_SALT
    digest = hmac.new(salt.encode("utf-8"), client_ip.strip().encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:16]


def _client_ip(request: Request) -> str:
    """Resolve caller IP from API Gateway sourceIp (never trusting X-Forwarded-For)."""
    aws_event = request.scope.get("aws.event")
    if isinstance(aws_event, dict):
        src_ip = (
            aws_event.get("requestContext", {})
            .get("http", {})
            .get("sourceIp")
        )
        if isinstance(src_ip, str) and src_ip.strip():
            return src_ip.strip()
    return request.client.host if request.client and request.client.host else "unknown"


def _checkin_to_live_update(
    train_id: str,
    checkin: dict[str, Any],
    *,
    retrieved_at: datetime,
) -> CanonicalUpdate | None:
    """Convert a stored station-snapped passenger check-in into an unverified CROWDSOURCED update.

    Rejects check-ins older than 90 minutes and clamps reported delay_minutes to [0, 720].
    """
    station_code = str(checkin.get("station_code") or "").strip().upper()
    observed_raw = checkin.get("observed_at")
    if not station_code or not observed_raw:
        return None
    try:
        observed_dt = datetime.fromisoformat(str(observed_raw))
        if observed_dt.tzinfo is None or observed_dt.utcoffset() is None:
            observed_dt = observed_dt.replace(tzinfo=timezone.utc)
        observed_utc = observed_dt.astimezone(timezone.utc)
        age_seconds = (retrieved_at - observed_utc).total_seconds()
        if age_seconds > 90 * 60:
            return None
        effective_retrieved = max(retrieved_at, observed_utc)
        clamped_delay = max(0, min(720, int(checkin.get("delay_minutes", 0))))
        return normalize_update(
            {
                "train_id": train_id.strip().upper(),
                "station_code": station_code,
                "observed_at": observed_utc,
                "scheduled_arrival": None,
                "actual_or_reported_arrival": None,
                "delay_minutes": clamped_delay,
                "source_type": SourceType.CROWDSOURCED.value,
                "source_name": str(
                    checkin.get("source_name") or "Passenger Station Check-in (Crowdsourced / Unverified)"
                ),
                "retrieved_at": effective_retrieved,
                "quality_flags": [],
            },
            retrieved_at=effective_retrieved,
        )
    except (ValueError, RecordValidationError):
        return None


def _resolve_crowdsourced_checkin(
    repo: JourneyRepository | None,
    train_id: str,
    *,
    retrieved_at: datetime,
) -> tuple[CanonicalUpdate | None, list[str]]:
    """Aggregate recent 90m check-ins by distinct reporter.

    Only the newest report per reporter counts, so one caller posting repeatedly cannot
    "corroborate" itself. A single reporter is capped at +120m; two or more distinct
    reporters use the median of their latest reports. Check-ins stored without a
    ``reporter_id`` (legacy records) are treated as one shared unknown reporter.
    """
    if repo is None:
        return None, []
    raw_items = repo.list_recent_train_checkins(train_id, limit=25)
    latest_by_reporter: dict[str, CanonicalUpdate] = {}
    for item in raw_items:  # newest first
        update = _checkin_to_live_update(train_id, item, retrieved_at=retrieved_at)
        if update is None:
            continue
        reporter = str(item.get("reporter_id") or "").strip() or _UNKNOWN_REPORTER
        latest_by_reporter.setdefault(reporter, update)
    valid = list(latest_by_reporter.values())
    if not valid:
        return None, []

    latest = max(valid, key=lambda u: u.observed_at)
    if len(valid) == 1:
        capped_delay = min(latest.delay_minutes, _SINGLE_REPORT_DELAY_CAP_MIN)
        capped = latest.model_copy(
            update={
                "delay_minutes": capped_delay,
                "source_name": (
                    "Passenger Station Check-in (1 uncorroborated report; capped at +120m)"
                ),
            }
        )
        return capped, ["PASSENGER_REPORTED_ANCHOR", "SINGLE_PASSENGER_UNCORROBORATED"]

    median_delay = round(statistics.median(u.delay_minutes for u in valid))
    consensus = latest.model_copy(
        update={
            "delay_minutes": median_delay,
            "source_name": (
                f"Passenger Station Check-ins ({len(valid)} distinct reporters median; crowdsourced)"
            ),
        }
    )
    return consensus, ["PASSENGER_REPORTED_ANCHOR"]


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
    scenario_source: Literal["DEFAULT", "ADMIN_BROADCAST", "GEO_WEATHER", "USER"] = "DEFAULT",
    repo: JourneyRepository | None = None,
    anchor_station_override: str | None = None,
    sync_crossing_weather: bool = False,
    crossing_weather_eval: RouteSpaceTimeEvaluation | None = None,
    schedule_clock_anchored: bool = False,
    passenger_reported_anchor: bool = False,
    extra_warnings: list[str] | None = None,
) -> tuple[JourneyPlanResponse, bool]:
    is_custom_route = False
    try:
        route = get_route_for_journey(train_id, origin_station, destination_station, journey_date)
    except RouteNotFoundError:
        custom_route = (
            resolve_custom_fleet_route(
                repo, train_id, origin_station, destination_station, journey_date
            )
            if repo is not None
            else None
        )
        if custom_route is None:
            raise
        route = custom_route
        is_custom_route = True
    first_station = route["stops"][0]["station_code"]
    stop_codes = {str(s["station_code"]).upper() for s in route["stops"]}
    effective_anchor_station = (
        anchor_station_override.strip().upper()
        if anchor_station_override and anchor_station_override.strip().upper() in stop_codes
        else first_station
    )

    st_eval: RouteSpaceTimeEvaluation | None = crossing_weather_eval
    if st_eval is None:
        try:
            st_eval = evaluate_route_crossing_weather(route.get("stops", []), journey_date)
        except Exception:
            logger.debug("Crossing-hour weather evaluation skipped.", exc_info=True)
            st_eval = None

    propagation_route = (
        _apply_crossing_weather_to_route(route, st_eval)
        if (sync_crossing_weather and st_eval is not None and not is_custom_route)
        else route
    )

    latest_update: CanonicalUpdate | None = None
    is_stale = False

    if scenario_mode == "LIVE":
        updates_resp = _load_updates_for_route(train_id)
        if updates_resp.updates:
            latest_update = max(updates_resp.updates, key=lambda u: u.observed_at)
            effective_delay = latest_update.delay_minutes
            warnings: list[str] = []
            if updates_resp.freshness_status.value == "STALE":
                is_stale = True
                warnings.append("STALE_OBSERVATION")
            provenance = SourceProvenance(
                type=updates_resp.source_type,
                name=updates_resp.source_name,
                observed_at=latest_update.observed_at,
                retrieved_at=updates_resp.retrieved_at,
                freshness=updates_resp.freshness_status,
                age_minutes=round(
                    (updates_resp.retrieved_at - latest_update.observed_at).total_seconds()
                    / 60.0,
                    2,
                ),
            )
        else:
            now_utc = datetime.now(timezone.utc)
            checkin_update, checkin_warnings = _resolve_crowdsourced_checkin(
                repo, route["train_id"], retrieved_at=now_utc
            )
            if checkin_update is not None:
                latest_update = checkin_update
                effective_delay = checkin_update.delay_minutes
                provenance = compute_source_provenance([checkin_update], retrieved_at=now_utc)
                warnings = list(checkin_warnings)
                if provenance.freshness == FreshnessStatus.STALE:
                    is_stale = True
                    warnings.append("STALE_OBSERVATION")
            else:
                effective_delay = 0
                warnings = ["NO_LIVE_UPDATES_FALLBACK"]
                provenance = SourceProvenance(
                    type=updates_resp.source_type,
                    name=updates_resp.source_name,
                    observed_at=None,
                    retrieved_at=updates_resp.retrieved_at,
                    freshness=updates_resp.freshness_status,
                    age_minutes=None,
                )
        effective_disruption = 1.0
        is_simulated = False
    else:
        applied = apply_scenario(
            train_id=route["train_id"],
            delay_minutes=initial_delay_minutes,
            disruption_factor=disruption_factor,
            preset_id=preset_id,
            station_code=effective_anchor_station,
            origin_station=None if is_custom_route else route["origin_station"],
            destination_station=None if is_custom_route else route["destination_station"],
            journey_date=None if is_custom_route else journey_date,
            simulate_stale=simulate_stale,
        )
        latest_update = applied.update
        effective_delay = applied.initial_delay_minutes
        effective_disruption = applied.disruption_factor
        is_stale = applied.simulate_stale
        provenance = applied.provenance
        warnings = list(applied.warnings)
        if schedule_clock_anchored and effective_anchor_station != first_station:
            warnings.append("SCHEDULE_CLOCK_ANCHORED")
        if passenger_reported_anchor:
            for code in (extra_warnings or ["PASSENGER_REPORTED_ANCHOR"]):
                if code not in warnings:
                    warnings.append(code)
        is_simulated = True

    effective_mode, mode_warnings = _resolve_effective_predictor_mode()
    warnings.extend(mode_warnings)

    propagation = propagate_route(
        propagation_route,
        latest_update=latest_update,
        initial_delay_minutes=effective_delay,
        disruption_factor=effective_disruption,
        is_stale=is_stale,
        enable_ml=(effective_mode == "LIGHTGBM"),
    )
    warnings.extend(propagation.warnings)

    enriched_sections = list(propagation.sections)
    if st_eval is not None:
        by_code = {c.station_code.upper(): c for c in st_eval.per_stop}
        enriched_sections = [
            sec.model_copy(
                update={
                    "crossing_time_ist": c.crossing_time_ist,
                    "visibility_km": c.visibility_km,
                    "temperature_c": c.temperature_c,
                    "humidity_pct": c.humidity_pct,
                    "fog_level": c.fog_level,
                    "fog_label": c.fog_label,
                    "is_disrupted": bool(sec.is_disrupted or c.fog_level != "CLEAR"),
                }
            )
            if (c := by_code.get(sec.station_code.upper())) is not None
            else sec
            for sec in propagation.sections
        ]

    connection_assessment: ConnectionAssessment | None = None
    alternatives = []
    if connection_input is not None:
        connection_assessment = evaluate_connection_risk(
            arrival=propagation.arrival,
            departure_at=connection_input.departure_at,
            minimum_transfer_minutes=connection_input.minimum_transfer_minutes,
            transfer_source=connection_input.transfer_source,
        )
        destination_tz = route["stops"][-1]["scheduled_arrival"].tzinfo
        anchor_date = connection_input.departure_at.astimezone(destination_tz).date()
        alternatives = get_alternatives(
            arrival=propagation.arrival,
            destination_station=route["destination_station"],
            minimum_transfer_minutes=connection_input.minimum_transfer_minutes,
            anchor_date=anchor_date,
            exclude_train_id=route["train_id"],
        )

    drivers = generate_explanation(
        propagation,
        provenance,
        sections_override=enriched_sections,
    )

    response = JourneyPlanResponse(
        journey_id=journey_id,
        train_id=route["train_id"],
        origin_station=route["origin_station"],
        destination_station=route["destination_station"],
        journey_date=journey_date,
        status="PREDICTED",
        source=provenance,
        arrival=propagation.arrival,
        sections=enriched_sections,
        connection=connection_assessment,
        alternatives=alternatives,
        drivers=drivers,
        method=propagation.method,
        model_version=propagation.model_version,
        scenario_source=scenario_source,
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

    anchor_station_override: str | None = None
    crossing_weather_eval: RouteSpaceTimeEvaluation | None = None
    sync_crossing_weather = False
    schedule_clock_anchored = False
    passenger_reported_anchor = False
    checkin_warnings: list[str] = []

    if scenario is None:
        if body.apply_corridor_weather:
            active_weather, has_admin_broadcast = get_active_weather_with_source(repo)
            if has_admin_broadcast:
                scenario_mode = "SIMULATED"
                preset_id = active_weather.preset_id
                delay_arg = active_weather.initial_delay_minutes
                disruption_arg = active_weather.disruption_factor
                simulate_stale = active_weather.simulate_stale
                scenario_source: Literal["DEFAULT", "ADMIN_BROADCAST", "GEO_WEATHER", "USER"] = "ADMIN_BROADCAST"
            else:
                geo_preset = ScenarioPresetId.CLEAR
                geo_factor = 1.0
                geo_delay = 0
                preview_route: dict[str, Any] | None = None
                try:
                    preview_route = get_route_for_journey(
                        body.train_id, body.origin_station, body.destination_station, body.journey_date
                    )
                    _, geo_preset, geo_factor, geo_delay = resolve_route_geo_weather(
                        repo, preview_route.get("stops", [])
                    )
                    st_eval = evaluate_route_crossing_weather(
                        preview_route.get("stops", []), body.journey_date
                    )
                    crossing_weather_eval = st_eval
                    if st_eval.source_name == "OPEN_METEO_HOURLY" or st_eval.worst_preset == ScenarioPresetId.SEVERE_FOG:
                        if st_eval.recommended_delay_minutes > geo_delay:
                            geo_delay = st_eval.recommended_delay_minutes
                        if geo_preset == ScenarioPresetId.CLEAR and st_eval.worst_preset != ScenarioPresetId.CLEAR:
                            geo_preset = st_eval.worst_preset
                            geo_factor = max(
                                geo_factor,
                                1.4 if st_eval.worst_preset == ScenarioPresetId.SEVERE_FOG else 1.2,
                            )
                    section_pairs = {
                        (str(s["from_station"]).upper(), str(s["to_station"]).upper())
                        for s in preview_route.get("sections", [])
                    }
                    if geo_preset != ScenarioPresetId.CLEAR:
                        geo_delay += get_route_fog_congestion_cascade(repo, section_pairs)
                except RouteNotFoundError:
                    pass

                checkin_update, checkin_warnings = _resolve_crowdsourced_checkin(
                    repo, body.train_id, retrieved_at=datetime.now(timezone.utc)
                )
                if checkin_update is not None:
                    checkin_delay = checkin_update.delay_minutes
                    anchor_station_override = checkin_update.station_code or None
                    passenger_reported_anchor = True
                    scenario_mode = "SIMULATED"
                    delay_arg = max(checkin_delay, geo_delay)
                    preset_id = (
                        geo_preset
                        if geo_preset != ScenarioPresetId.CLEAR
                        else (
                            ScenarioPresetId.MODERATE_DELAY
                            if checkin_delay >= 15
                            else ScenarioPresetId.CLEAR
                        )
                    )
                    disruption_arg = max(geo_factor, 1.15 if delay_arg >= 15 else 1.0)
                    simulate_stale = False
                    scenario_source = "USER"
                    sync_crossing_weather = geo_preset != ScenarioPresetId.CLEAR or geo_delay > 0
                elif geo_preset != ScenarioPresetId.CLEAR or geo_delay > 0:
                    scenario_mode = "SIMULATED"
                    preset_id = geo_preset
                    delay_arg = geo_delay
                    disruption_arg = geo_factor
                    simulate_stale = False
                    scenario_source = "GEO_WEATHER"
                    sync_crossing_weather = True
                else:
                    scenario_mode = "SIMULATED"
                    preset_id = active_weather.preset_id
                    delay_arg = active_weather.initial_delay_minutes
                    disruption_arg = active_weather.disruption_factor
                    simulate_stale = active_weather.simulate_stale
                    scenario_source = "DEFAULT"

                if anchor_station_override is None and preview_route is not None:
                    clock_station = resolve_live_schedule_anchor(
                        preview_route.get("stops", []),
                        delay_minutes=delay_arg or 0,
                    )
                    if clock_station is not None:
                        anchor_station_override = clock_station
                        schedule_clock_anchored = True
        else:
            scenario_mode = "SIMULATED"
            preset_id = None
            delay_arg = 0
            disruption_arg = 1.0
            simulate_stale = False
            scenario_source = "DEFAULT"
    else:
        scenario_source = "USER"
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
            scenario_source=scenario_source,
            repo=repo,
            anchor_station_override=anchor_station_override,
            sync_crossing_weather=sync_crossing_weather,
            crossing_weather_eval=crossing_weather_eval,
            schedule_clock_anchored=schedule_clock_anchored,
            passenger_reported_anchor=passenger_reported_anchor,
            extra_warnings=checkin_warnings,
        )
    except RouteNotFoundError as exc:
        raise _http_error(404, "ROUTE_NOT_FOUND", str(exc)) from exc
    except (
        RecordValidationError,
        ScenarioError,
        PropagationError,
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
    # The sort key is the call time, not source.retrieved_at (which can be a fixed
    # fixture time), so runs never overwrite each other and "latest" is by call.
    # META and the first prediction are two writes; if the second fails, GET returns
    # 404 until a simulate call writes a prediction.
    repo.save_prediction_run(
        journey_id,
        datetime.now(timezone.utc),
        response,
        ttl_seconds=ttl_seconds,
        is_simulated=is_simulated,
    )
    return response


@router.get("/v1/journeys/{journey_id}", response_model=JourneyPlanResponse)
def get_journey(
    journey_id: JourneyId,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> JourneyPlanResponse:
    """Load the latest persisted prediction for a journey from DynamoDB."""
    try:
        record = repo.get_journey(journey_id, include_alerts=False)
    except ValueError as exc:
        raise _http_error(422, "INVALID_JOURNEY_ID", str(exc)) from exc

    if record is None or record.get("latest_prediction") is None:
        raise _http_error(404, "JOURNEY_NOT_FOUND", f"Journey '{journey_id}' was not found.")

    latest_payload = record["latest_prediction"].get("payload")
    try:
        return JourneyPlanResponse.model_validate(latest_payload)
    except ValidationError as exc:
        logger.error(
            "corrupt journey prediction journey_id=%s errors=%d", journey_id, exc.error_count()
        )
        raise _http_error(500, "CORRUPT_JOURNEY_RECORD", "Stored journey prediction is invalid.") from exc


@router.post("/v1/journeys/{journey_id}/simulate", response_model=JourneyPlanResponse)
def simulate_journey(
    journey_id: JourneyId,
    body: SimulateRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
) -> JourneyPlanResponse:
    """Re-run an existing journey under a simulated delay/fog scenario and persist it."""
    try:
        record = repo.get_journey(journey_id, include_alerts=False)
    except ValueError as exc:
        raise _http_error(422, "INVALID_JOURNEY_ID", str(exc)) from exc

    if record is None or record.get("meta") is None:
        raise _http_error(404, "JOURNEY_NOT_FOUND", f"Journey '{journey_id}' was not found.")

    meta_payload = record["meta"].get("payload") or {}
    try:
        saved_req = JourneyPlanRequest.model_validate(meta_payload)
    except ValidationError as exc:
        logger.error(
            "corrupt journey metadata journey_id=%s errors=%d", journey_id, exc.error_count()
        )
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
            scenario_source="USER",
            repo=repo,
        )
    except RouteNotFoundError as exc:
        raise _http_error(404, "ROUTE_NOT_FOUND", str(exc)) from exc
    except (
        RecordValidationError,
        ScenarioError,
        PropagationError,
        ConnectionRiskError,
        AlternativesError,
        DataProviderError,
    ) as exc:
        raise _http_error(422, "INVALID_SIMULATION_REQUEST", str(exc)) from exc

    if body.persist:
        repo.save_prediction_run(
            record["journey_id"],
            datetime.now(timezone.utc),
            response,
            ttl_seconds=_SIMULATED_TTL_SECONDS,
            is_simulated=True,
        )
        # Keep META alive as long as its newest prediction run.
        repo.refresh_journey_ttl(record["journey_id"], _SIMULATED_TTL_SECONDS)
    return response


@router.post("/v1/journeys/{journey_id}/alerts", response_model=AlertSubscriptionResponse)
def subscribe_journey_alert(
    journey_id: JourneyId,
    body: AlertSubscriptionRequest,
    repo: JourneyRepository = Depends(get_journey_repository),
    sns_publish: SnsPublishFn | None = Depends(get_sns_publisher),
) -> AlertSubscriptionResponse:
    """Persist an alert subscription in DynamoDB and publish a notification via Amazon SNS."""
    try:
        record = repo.get_journey(journey_id, include_alerts=False)
    except ValueError as exc:
        raise _http_error(422, "INVALID_JOURNEY_ID", str(exc)) from exc

    if record is None or record.get("latest_prediction") is None:
        raise _http_error(404, "JOURNEY_NOT_FOUND", f"Journey '{journey_id}' was not found.")

    latest_payload = record["latest_prediction"].get("payload")
    try:
        latest_pred = JourneyPlanResponse.model_validate(latest_payload)
    except ValidationError as exc:
        logger.error(
            "corrupt journey prediction journey_id=%s errors=%d", journey_id, exc.error_count()
        )
        raise _http_error(500, "CORRUPT_JOURNEY_RECORD", "Stored journey prediction is invalid.") from exc

    try:
        alert_decision = evaluate_and_format_alert(latest_pred, body.threshold)
    except AlertLogicError as exc:
        raise _http_error(422, "INVALID_ALERT_REQUEST", str(exc)) from exc

    triggered = alert_decision.should_send
    subject = alert_decision.subject
    message = alert_decision.body
    alert_id = f"al_{uuid.uuid4().hex[:12]}"
    masked_dest = mask_email(body.destination)
    is_simulated = latest_pred.source.type.value == "SIMULATED"
    ttl_seconds = _SIMULATED_TTL_SECONDS if is_simulated else None

    sns_message_id: str | None = None
    published = False
    if sns_publish is not None:
        # Publish only when the threshold is met. The endpoint is unauthenticated and
        # every publish fans out to all subscribers of the shared topic.
        if triggered and subject is not None and message is not None:
            try:
                publish_resp = sns_publish(subject, message) or {}
                sns_message_id = publish_resp.get("MessageId")
                published = True
            except (ClientError, BotoCoreError) as exc:
                logger.error(
                    "sns publish failed journey_id=%s alert_id=%s error=%s",
                    journey_id,
                    alert_id,
                    type(exc).__name__,
                )
                raise _http_error(
                    502,
                    "SNS_PUBLISH_FAILED",
                    "Could not publish alert notification via Amazon SNS.",
                ) from exc

        status = AlertStatus.SUBSCRIBED
        notice = (
            "Alert triggered and published to the shared RailETA SNS topic. "
            if triggered
            else "Alert saved; threshold not met, so nothing was published. "
        ) + (
            "Notifications go to the topic's confirmed subscribers, not to the address "
            "entered here. Verify with official railway sources."
        )
    else:
        status = AlertStatus.PENDING_CONFIRMATION
        notice = (
            "Alert subscription saved locally (SNS_TOPIC_ARN not configured). "
            "Alerts depend on update availability; verify with official railway sources."
        )

    response = AlertSubscriptionResponse(
        alert_id=alert_id,
        journey_id=record["journey_id"],
        status=status,
        destination=masked_dest,
        channel=body.channel,
        threshold=body.threshold,
        notice=notice,
    )

    alert_record = {
        **response.model_dump(mode="json"),
        "enabled": True,
        "triggered": triggered,
        "last_sent_at": datetime.now(timezone.utc).isoformat() if published else None,
        "sns_message_id": sns_message_id,
    }
    repo.save_alert(
        record["journey_id"],
        alert_id,
        alert_record,
        ttl_seconds=ttl_seconds,
        is_simulated=is_simulated,
    )
    logger.info(
        "alert saved journey_id=%s alert_id=%s threshold=%s sns_published=%s",
        record["journey_id"],
        alert_id,
        body.threshold.value,
        published,
    )
    return response


@router.get("/v1/trains/{train_id}/updates", response_model=TrainUpdatesResponse)
def read_train_updates(
    train_id: TrainId,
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
    station_code: StationCode,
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
