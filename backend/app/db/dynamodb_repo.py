"""DynamoDB single-table repository for RAILETA journeys, predictions, and alerts.

Table key design (TRD Section 9 / infra/template.yaml):
    - Journey metadata:  PK="JOURNEY#{journey_id}", SK="META"
    - Prediction run:    PK="JOURNEY#{journey_id}", SK="PREDICTION#{timestamp_iso}"
    - Alert subscription:PK="JOURNEY#{journey_id}", SK="ALERT#{alert_id}"
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
import math
import os
import re
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import BaseModel

_FORBIDDEN_PII_KEYS = frozenset(
    {
        "aadhaar",
        "address",
        "email",
        "full_name",
        "gov_id",
        "mobile",
        "pan",
        "passenger_name",
        "phone",
        "phone_number",
        "pnr",
        "user_email",
    }
)
_EMAIL_RE = re.compile(r"^([^@\s]+)@([^@\s]+\.[^@\s]+)$")


def _resolve_table_name(table_name: str | None = None) -> str:
    resolved = (
        (table_name or "").strip()
        or os.environ.get("DYNAMODB_TABLE", "").strip()
        or os.environ.get("DYNAMODB_TABLE_NAME", "").strip()
    )
    if not resolved:
        raise RuntimeError(
            "DYNAMODB_TABLE (or DYNAMODB_TABLE_NAME) environment variable is required."
        )
    return resolved


def _require_identifier(value: str, field_name: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned or "#" in cleaned:
        raise ValueError(f"{field_name} must be a non-empty string without '#'.")
    return cleaned


def normalize_utc_iso(value: datetime | str | None = None) -> str:
    """Normalize a datetime or ISO-8601 string to canonical UTC ISO-8601.

    Uses fixed microsecond precision with ``Z`` suffix so ``PREDICTION#<ts>``
    sort keys always order chronologically in DynamoDB.
    """
    if value is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("Timestamp string must not be empty.")
        dt = datetime.fromisoformat(raw)
    else:
        raise TypeError("Timestamp must be a datetime, ISO-8601 string, or None.")

    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must include an explicit timezone offset (ISO-8601).")

    return (
        dt.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def mask_email(value: str) -> str:
    """Mask an email address before persisting alert metadata to DynamoDB."""
    cleaned = value.strip()
    match = _EMAIL_RE.fullmatch(cleaned)
    if not match:
        # Not an email (for example an SMS number): never store it in plain text.
        return f"***{cleaned[-2:]}" if len(cleaned) >= 6 else "***"
    local, domain = match.groups()
    if len(local) <= 2:
        masked_local = f"{local[0]}***"
    else:
        masked_local = f"{local[:2]}***"
    return f"{masked_local}@{domain.lower()}"


def _to_json_compatible(value: Any, *, path: str = "") -> Any:
    """Convert Pydantic models, datetimes, and mappings into plain JSON-safe values."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")

    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in _FORBIDDEN_PII_KEYS:
                raise ValueError(
                    f"Refusing to persist potential PII field '{key_str}' in DynamoDB."
                )
            child_path = f"{path}.{key_str}" if path else key_str
            result[key_str] = _to_json_compatible(item, path=child_path)
        return result

    if isinstance(value, list | tuple):
        return [_to_json_compatible(item, path=path) for item in value]

    if isinstance(value, datetime):
        return normalize_utc_iso(value)

    if isinstance(value, date):
        return value.isoformat()

    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float value is not supported at '{path}'.")
        return Decimal(str(value))

    return value


def _to_dynamo_value(value: Any) -> Any:
    """Recursively convert Python floats to Decimal for DynamoDB boto3 calls."""
    if isinstance(value, Mapping):
        return {str(k): _to_dynamo_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_to_dynamo_value(v) for v in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite float value cannot be stored in DynamoDB.")
        return Decimal(str(value))
    return value


def _from_dynamo_value(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to int/float."""
    if isinstance(value, Mapping):
        return {str(k): _from_dynamo_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamo_value(v) for v in value]
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    return value


def _is_simulated_payload(payload: Mapping[str, Any], is_simulated: bool | None) -> bool:
    if is_simulated is not None:
        return is_simulated

    source = payload.get("source")
    if isinstance(source, Mapping) and str(source.get("type", "")).upper() == "SIMULATED":
        return True
    if str(payload.get("source_type", "")).upper() == "SIMULATED":
        return True

    scenario = payload.get("scenario")
    if isinstance(scenario, Mapping) and str(scenario.get("mode", "")).upper() == "SIMULATED":
        return True
    if str(payload.get("mode", "")).upper() == "SIMULATED":
        return True

    return False


def _build_ttl(
    payload: Mapping[str, Any],
    *,
    ttl_seconds: int | None,
    is_simulated: bool | None,
    reference_iso: str,
) -> int | None:
    if ttl_seconds is None:
        return None
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be a positive integer.")
    if not _is_simulated_payload(payload, is_simulated):
        return None
    ref_dt = datetime.fromisoformat(reference_iso)
    return int(ref_dt.timestamp()) + int(ttl_seconds)


def _normalize_timestamp_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure known ISO timestamp fields inside top-level payload are UTC ISO-8601."""
    for field in ("created_at", "updated_at", "predicted_at", "retrieved_at", "observed_at", "last_sent_at"):
        val = payload.get(field)
        if isinstance(val, str) and val.strip():
            payload[field] = normalize_utc_iso(val)
    return payload


class JourneyRepository:
    """Single-table DynamoDB repository for journeys, prediction runs, and alerts."""

    def __init__(
        self,
        table_name: str | None = None,
        *,
        table: Any | None = None,
        dynamodb_resource: Any | None = None,
        region_name: str | None = None,
    ) -> None:
        if table is not None:
            self._table = table
            self.table_name = (table_name or getattr(table, "name", "") or "mock-table").strip()
            return

        self.table_name = _resolve_table_name(table_name)
        if dynamodb_resource is not None:
            resource = dynamodb_resource
        else:
            resource_kwargs: dict[str, Any] = {}
            if region_name:
                resource_kwargs["region_name"] = region_name
            resource = boto3.resource("dynamodb", **resource_kwargs)
        self._table = resource.Table(self.table_name)

    @staticmethod
    def journey_pk(journey_id: str) -> str:
        return f"JOURNEY#{_require_identifier(journey_id, 'journey_id')}"

    @staticmethod
    def prediction_sk(timestamp_iso: str | datetime) -> tuple[str, str]:
        normalized_ts = normalize_utc_iso(timestamp_iso)
        return f"PREDICTION#{normalized_ts}", normalized_ts

    @staticmethod
    def alert_sk(alert_id: str) -> str:
        return f"ALERT#{_require_identifier(alert_id, 'alert_id')}"

    def save_journey(
        self,
        journey_id: str,
        meta_payload: Mapping[str, Any] | BaseModel,
        *,
        ttl_seconds: int | None = None,
        is_simulated: bool | None = None,
    ) -> dict[str, Any]:
        """Persist journey metadata at ``PK=JOURNEY#{journey_id}, SK=META``."""
        clean_id = _require_identifier(journey_id, "journey_id")
        clean_payload = _normalize_timestamp_fields(_to_json_compatible(meta_payload))
        if not isinstance(clean_payload, dict):
            raise TypeError("meta_payload must be a mapping or Pydantic model.")

        now_iso = normalize_utc_iso()
        created_at = clean_payload.get("created_at") or now_iso
        item: dict[str, Any] = {
            "PK": self.journey_pk(clean_id),
            "SK": "META",
            "entity_type": "JOURNEY_META",
            "journey_id": clean_id,
            "created_at": created_at,
            "updated_at": now_iso,
            "payload": clean_payload,
        }
        for summary_key in (
            "train_id",
            "origin_station",
            "destination_station",
            "journey_date",
            "status",
        ):
            if summary_key in clean_payload and clean_payload[summary_key] is not None:
                item[summary_key] = clean_payload[summary_key]

        ttl = _build_ttl(
            clean_payload,
            ttl_seconds=ttl_seconds,
            is_simulated=is_simulated,
            reference_iso=now_iso,
        )
        if ttl is not None:
            item["ttl"] = ttl

        self._table.put_item(Item=_to_dynamo_value(item))
        return _from_dynamo_value(item)

    def save_prediction_run(
        self,
        journey_id: str,
        timestamp_iso: str | datetime,
        prediction_payload: Mapping[str, Any] | BaseModel,
        *,
        ttl_seconds: int | None = None,
        is_simulated: bool | None = None,
    ) -> dict[str, Any]:
        """Persist a prediction run at ``PK=JOURNEY#{journey_id}, SK=PREDICTION#{timestamp_iso}``."""
        clean_id = _require_identifier(journey_id, "journey_id")
        sk, normalized_ts = self.prediction_sk(timestamp_iso)
        clean_payload = _normalize_timestamp_fields(_to_json_compatible(prediction_payload))
        if not isinstance(clean_payload, dict):
            raise TypeError("prediction_payload must be a mapping or Pydantic model.")

        item: dict[str, Any] = {
            "PK": self.journey_pk(clean_id),
            "SK": sk,
            "entity_type": "PREDICTION_RUN",
            "journey_id": clean_id,
            "predicted_at": normalized_ts,
            "payload": clean_payload,
        }

        for summary_key in ("method", "model_version", "warnings", "status"):
            if summary_key in clean_payload and clean_payload[summary_key] is not None:
                item[summary_key] = clean_payload[summary_key]

        source = clean_payload.get("source")
        if isinstance(source, Mapping) and source.get("type"):
            item["source_type"] = source["type"]
        elif clean_payload.get("source_type"):
            item["source_type"] = clean_payload["source_type"]

        arrival = clean_payload.get("arrival")
        if isinstance(arrival, Mapping):
            for q_key in ("p10", "p50", "p90"):
                if arrival.get(q_key):
                    item[q_key] = normalize_utc_iso(arrival[q_key])

        connection = clean_payload.get("connection")
        if isinstance(connection, Mapping) and connection.get("risk_band"):
            item["risk_band"] = connection["risk_band"]

        ttl = _build_ttl(
            clean_payload,
            ttl_seconds=ttl_seconds,
            is_simulated=is_simulated,
            reference_iso=normalized_ts,
        )
        if ttl is not None:
            item["ttl"] = ttl

        self._table.put_item(Item=_to_dynamo_value(item))
        return _from_dynamo_value(item)

    def save_alert(
        self,
        journey_id: str,
        alert_id: str,
        alert_payload: Mapping[str, Any] | BaseModel,
        *,
        ttl_seconds: int | None = None,
        is_simulated: bool | None = None,
    ) -> dict[str, Any]:
        """Persist an alert subscription at ``PK=JOURNEY#{journey_id}, SK=ALERT#{alert_id}``."""
        clean_id = _require_identifier(journey_id, "journey_id")
        clean_alert_id = _require_identifier(alert_id, "alert_id")
        clean_payload = _normalize_timestamp_fields(_to_json_compatible(alert_payload))
        if not isinstance(clean_payload, dict):
            raise TypeError("alert_payload must be a mapping or Pydantic model.")

        if isinstance(clean_payload.get("destination"), str):
            clean_payload["destination"] = mask_email(clean_payload["destination"])

        now_iso = normalize_utc_iso()
        item: dict[str, Any] = {
            "PK": self.journey_pk(clean_id),
            "SK": self.alert_sk(clean_alert_id),
            "entity_type": "ALERT_SUBSCRIPTION",
            "journey_id": clean_id,
            "alert_id": clean_alert_id,
            "created_at": clean_payload.get("created_at") or now_iso,
            "updated_at": now_iso,
            "payload": clean_payload,
        }

        for summary_key in (
            "destination",
            "channel",
            "threshold",
            "status",
            "enabled",
            "last_sent_at",
        ):
            if summary_key in clean_payload and clean_payload[summary_key] is not None:
                item[summary_key] = clean_payload[summary_key]

        ttl = _build_ttl(
            clean_payload,
            ttl_seconds=ttl_seconds,
            is_simulated=is_simulated,
            reference_iso=now_iso,
        )
        if ttl is not None:
            item["ttl"] = ttl

        self._table.put_item(Item=_to_dynamo_value(item))
        return _from_dynamo_value(item)

    @staticmethod
    def _is_expired(item: Mapping[str, Any], now_epoch: int) -> bool:
        """DynamoDB deletes TTL items lazily (up to ~48h), so also filter on read."""
        ttl = item.get("ttl")
        return ttl is not None and int(ttl) <= now_epoch

    def refresh_journey_ttl(self, journey_id: str, ttl_seconds: int) -> bool:
        """Extend the TTL of a simulated journey's ``META`` item. No-op without a TTL."""
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be a positive integer.")
        key = {"PK": self.journey_pk(journey_id), "SK": "META"}
        raw = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
        if not raw or raw.get("ttl") is None:
            return False
        now = datetime.now(timezone.utc)
        raw["ttl"] = int(now.timestamp()) + int(ttl_seconds)
        raw["updated_at"] = normalize_utc_iso(now)
        self._table.put_item(Item=raw)
        return True

    def get_journey(
        self, journey_id: str, *, include_alerts: bool = True
    ) -> dict[str, Any] | None:
        """Return ``META``, the latest ``PREDICTION#`` and (optionally) alerts.

        Reads ``META`` with ``GetItem`` and the newest prediction with a
        one-item descending query, so cost does not grow with the number of
        prediction runs. Expired (TTL) items are treated as absent.
        """
        clean_id = _require_identifier(journey_id, "journey_id")
        pk = self.journey_pk(clean_id)
        now_epoch = int(datetime.now(timezone.utc).timestamp())

        meta_raw = self._table.get_item(
            Key={"PK": pk, "SK": "META"}, ConsistentRead=True
        ).get("Item")
        meta_item = (
            _from_dynamo_value(meta_raw)
            if meta_raw and not self._is_expired(meta_raw, now_epoch)
            else None
        )

        latest_response = self._table.query(
            KeyConditionExpression=Key("PK").eq(pk) & Key("SK").begins_with("PREDICTION#"),
            ConsistentRead=True,
            ScanIndexForward=False,
            Limit=1,
        )
        latest_raw = next(iter(latest_response.get("Items") or []), None)
        latest_item = (
            _from_dynamo_value(latest_raw)
            if latest_raw and not self._is_expired(latest_raw, now_epoch)
            else None
        )

        alert_items: list[dict[str, Any]] = []
        if include_alerts:
            query_kwargs: dict[str, Any] = {
                "KeyConditionExpression": Key("PK").eq(pk) & Key("SK").begins_with("ALERT#"),
                "ConsistentRead": True,
            }
            while True:
                response = self._table.query(**query_kwargs)
                alert_items.extend(
                    _from_dynamo_value(item)
                    for item in (response.get("Items") or [])
                    if not self._is_expired(item, now_epoch)
                )
                last_key = response.get("LastEvaluatedKey")
                if not last_key:
                    break
                query_kwargs["ExclusiveStartKey"] = last_key
            alert_items.sort(key=lambda item: str(item.get("SK", "")))

        if meta_item is None and latest_item is None and not alert_items:
            return None

        return {
            "journey_id": clean_id,
            "meta": meta_item,
            "latest_prediction": latest_item,
            "alerts": alert_items,
        }

    def save_corridor_weather(self, weather_payload: Any) -> dict[str, Any]:
        """Persist the active Admin corridor weather broadcast (``CORRIDOR#GLOBAL`` / ``WEATHER``)."""
        now_iso = normalize_utc_iso()
        item: dict[str, Any] = {
            "PK": "CORRIDOR#GLOBAL",
            "SK": "WEATHER",
            "entity_type": "CORRIDOR_WEATHER",
            "updated_at": now_iso,
            "payload": _to_json_compatible(weather_payload),
        }
        self._table.put_item(Item=_to_dynamo_value(item))
        return item

    def get_corridor_weather(self) -> dict[str, Any] | None:
        """Load the active Admin corridor weather broadcast, if set."""
        raw = self._table.get_item(
            Key={"PK": "CORRIDOR#GLOBAL", "SK": "WEATHER"},
            ConsistentRead=True,
        ).get("Item")
        if not raw:
            return None
        parsed = _from_dynamo_value(raw)
        payload = parsed.get("payload")
        return payload if isinstance(payload, dict) else None

    def save_custom_fleet_train(self, train_id: str, train_payload: Any) -> dict[str, Any]:
        """Persist a custom Admin-added train in the simulation fleet."""
        clean_train = _require_identifier(train_id.upper(), "train_id")
        now_iso = normalize_utc_iso()
        item: dict[str, Any] = {
            "PK": "FLEET#CUSTOM",
            "SK": f"TRAIN#{clean_train}",
            "entity_type": "CUSTOM_FLEET_TRAIN",
            "train_id": clean_train,
            "updated_at": now_iso,
            "payload": _to_json_compatible(train_payload),
        }
        self._table.put_item(Item=_to_dynamo_value(item))
        return item

    def get_custom_fleet_train(self, train_id: str) -> dict[str, Any] | None:
        """Load a single custom Admin-added train by ID (O(1) GetItem lookup)."""
        clean_train = _require_identifier(train_id.upper(), "train_id")
        raw = self._table.get_item(
            Key={"PK": "FLEET#CUSTOM", "SK": f"TRAIN#{clean_train}"},
            ConsistentRead=True,
        ).get("Item")
        if not raw:
            return None
        parsed = _from_dynamo_value(raw)
        payload = parsed.get("payload")
        return payload if isinstance(payload, dict) else None

    def list_custom_fleet_trains(self) -> list[dict[str, Any]]:
        """List all custom Admin-added trains persisted in DynamoDB."""
        results: list[dict[str, Any]] = []
        query_kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq("FLEET#CUSTOM") & Key("SK").begins_with("TRAIN#"),
            "ConsistentRead": True,
        }
        while True:
            response = self._table.query(**query_kwargs)
            for item in response.get("Items") or []:
                parsed = _from_dynamo_value(item)
                payload = parsed.get("payload")
                if isinstance(payload, dict):
                    results.append(payload)
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            query_kwargs["ExclusiveStartKey"] = last_key
        return results

    def delete_custom_fleet_train(self, train_id: str) -> bool:
        """Atomically delete a custom Admin-added train; return False if absent."""
        clean_train = _require_identifier(train_id.upper(), "train_id")
        try:
            self._table.delete_item(
                Key={"PK": "FLEET#CUSTOM", "SK": f"TRAIN#{clean_train}"},
                ConditionExpression="attribute_exists(PK)",
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def save_weather_grid(self, grid_payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist the 25-zone Open-Meteo geo-weather snapshot."""
        now_iso = normalize_utc_iso()
        item: dict[str, Any] = {
            "PK": "CORRIDOR#WEATHER_GRID",
            "SK": "CURRENT",
            "entity_type": "WEATHER_GRID",
            "updated_at": now_iso,
            "payload": _to_json_compatible(grid_payload),
        }
        self._table.put_item(Item=_to_dynamo_value(item))
        return item

    def get_weather_grid(self) -> dict[str, Any] | None:
        """Load the persisted 25-zone weather grid if present."""
        raw = self._table.get_item(
            Key={"PK": "CORRIDOR#WEATHER_GRID", "SK": "CURRENT"},
            ConsistentRead=True,
        ).get("Item")
        if not raw:
            return None
        parsed = _from_dynamo_value(raw)
        payload = parsed.get("payload")
        return payload if isinstance(payload, dict) else None

    def save_train_checkin(
        self,
        train_id: str,
        observed_at: datetime | str,
        checkin_payload: Mapping[str, Any],
        *,
        ttl_seconds: int = 86400,
    ) -> dict[str, Any]:
        """Persist a non-PII station-snapped passenger check-in at ``TRAIN#{id} / UPDATE#{ts}``."""
        clean_train = _require_identifier(train_id.upper(), "train_id")
        clean_payload = _normalize_timestamp_fields(_to_json_compatible(checkin_payload))
        if not isinstance(clean_payload, dict):
            raise TypeError("checkin_payload must be a mapping.")
        if "lat" in clean_payload or "lng" in clean_payload:
            raise ValueError("Raw GPS coordinates must not be persisted in train check-ins.")
        ts_iso = normalize_utc_iso(observed_at)
        ttl = int(datetime.now(timezone.utc).timestamp()) + max(60, int(ttl_seconds))
        item: dict[str, Any] = {
            "PK": f"TRAIN#{clean_train}",
            "SK": f"UPDATE#{ts_iso}",
            "entity_type": "TRAIN_CHECKIN",
            "train_id": clean_train,
            "observed_at": ts_iso,
            "ttl": ttl,
            "payload": clean_payload,
        }
        self._table.put_item(Item=_to_dynamo_value(item))
        return _from_dynamo_value(item)

    def list_recent_train_checkins(
        self, train_id: str, *, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Load up to ``limit`` recent non-expired check-ins for a train (newest first)."""
        clean_train = _require_identifier(train_id.upper(), "train_id")
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        response = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"TRAIN#{clean_train}") & Key("SK").begins_with("UPDATE#"),
            ConsistentRead=True,
            ScanIndexForward=False,
            Limit=max(1, min(25, limit)),
        )
        results: list[dict[str, Any]] = []
        for item in response.get("Items") or []:
            if self._is_expired(item, now_epoch):
                continue
            parsed = _from_dynamo_value(item)
            payload = parsed.get("payload")
            if isinstance(payload, dict):
                results.append(payload)
        return results

    def get_latest_train_checkin(self, train_id: str) -> dict[str, Any] | None:
        """Load the latest non-expired check-in for a train."""
        items = self.list_recent_train_checkins(train_id, limit=5)
        return items[0] if items else None

    def save_helpline_ticket(
        self,
        ticket_id: str,
        ticket_payload: Mapping[str, Any],
        *,
        ttl_seconds: int = 7 * 86400,
    ) -> dict[str, Any]:
        """Persist a zero-PII helpline issue ticket under ``HELPLINE#TICKETS``."""
        clean_id = _require_identifier(ticket_id, "ticket_id")
        clean_payload = _normalize_timestamp_fields(_to_json_compatible(ticket_payload))
        if not isinstance(clean_payload, dict):
            raise TypeError("ticket_payload must be a mapping.")
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        item: dict[str, Any] = {
            "PK": "HELPLINE#TICKETS",
            "SK": f"TICKET#{clean_id}",
            "entity_type": "HELPLINE_TICKET",
            "ticket_id": clean_id,
            "created_at": str(clean_payload.get("created_at") or normalize_utc_iso()),
            "ttl": now_epoch + max(300, int(ttl_seconds)),
            "payload": clean_payload,
        }
        self._table.put_item(Item=_to_dynamo_value(item))
        return _from_dynamo_value(clean_payload)

    def get_helpline_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        """Load one helpline ticket by ID if present and non-expired."""
        clean_id = _require_identifier(ticket_id, "ticket_id")
        raw = self._table.get_item(
            Key={"PK": "HELPLINE#TICKETS", "SK": f"TICKET#{clean_id}"},
            ConsistentRead=True,
        ).get("Item")
        if not raw:
            return None
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        if self._is_expired(raw, now_epoch):
            return None
        parsed = _from_dynamo_value(raw)
        payload = parsed.get("payload")
        return payload if isinstance(payload, dict) else None

    def list_helpline_tickets(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None, int]:
        """List non-expired helpline tickets using bounded DynamoDB keyset pagination."""
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        page_size = max(1, min(100, limit))
        batch_limit = max(page_size * 2, 25)
        max_scanned_items = 250

        matched: list[tuple[str, dict[str, Any]]] = []
        query_kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq("HELPLINE#TICKETS") & Key("SK").begins_with("TICKET#"),
            "ConsistentRead": True,
            "ScanIndexForward": False,
            "Limit": batch_limit,
        }
        if cursor and cursor.startswith("after:"):
            after_id = cursor[6:].strip()
            if after_id:
                query_kwargs["ExclusiveStartKey"] = {
                    "PK": "HELPLINE#TICKETS",
                    "SK": f"TICKET#{after_id}",
                }

        scanned = 0
        last_key: dict[str, Any] | None = None
        while scanned < max_scanned_items and len(matched) <= page_size:
            response = self._table.query(**query_kwargs)
            items = response.get("Items") or []
            for item in items:
                scanned += 1
                if self._is_expired(item, now_epoch):
                    continue
                parsed = _from_dynamo_value(item)
                payload = parsed.get("payload")
                if not isinstance(payload, dict):
                    continue
                if status and str(payload.get("status") or "").upper() != status.upper():
                    continue
                if category and str(payload.get("category") or "").upper() != category.upper():
                    continue
                matched.append((str(item.get("SK", "")), payload))
                if len(matched) > page_size:
                    break
            last_key = response.get("LastEvaluatedKey")
            if len(matched) > page_size or not last_key:
                break
            query_kwargs["ExclusiveStartKey"] = last_key

        page = [payload for _, payload in matched[:page_size]]
        next_cursor: str | None = None
        if len(matched) > page_size and page:
            last_id = str(page[-1].get("ticket_id") or "")
            if last_id:
                next_cursor = f"after:{last_id}"
        elif last_key and isinstance(last_key.get("SK"), str):
            raw_sk = last_key["SK"]
            if raw_sk.startswith("TICKET#"):
                next_cursor = f"after:{raw_sk[7:]}"

        return page, next_cursor, len(page) if next_cursor else len(matched)

    def update_helpline_ticket_status(
        self,
        ticket_id: str,
        *,
        status: str,
        operator_note: str = "",
    ) -> dict[str, Any] | None:
        """Atomically update ticket status/operator note while preserving original TTL and token hash."""
        clean_id = _require_identifier(ticket_id, "ticket_id")
        now_iso = normalize_utc_iso()
        try:
            resp = self._table.update_item(
                Key={"PK": "HELPLINE#TICKETS", "SK": f"TICKET#{clean_id}"},
                ConditionExpression="attribute_exists(PK)",
                UpdateExpression=(
                    "SET #payload.#status = :status, "
                    "#payload.#op_note = :note, "
                    "#payload.#updated_at = :updated_at"
                ),
                ExpressionAttributeNames={
                    "#payload": "payload",
                    "#status": "status",
                    "#op_note": "operator_note",
                    "#updated_at": "updated_at",
                },
                ExpressionAttributeValues=_to_dynamo_value(
                    {
                        ":status": status,
                        ":note": operator_note.strip() or None,
                        ":updated_at": now_iso,
                    }
                ),
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise

        attrs = _from_dynamo_value(resp.get("Attributes") or {})
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        if self._is_expired(attrs, now_epoch):
            return None
        payload = attrs.get("payload")
        return payload if isinstance(payload, dict) else None
