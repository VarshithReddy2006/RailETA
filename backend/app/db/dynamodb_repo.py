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
        return cleaned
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

    def get_journey(self, journey_id: str) -> dict[str, Any] | None:
        """Query ``PK=JOURNEY#{journey_id}`` and return ``META`` + latest ``PREDICTION#``."""
        pk = self.journey_pk(journey_id)
        items: list[dict[str, Any]] = []
        query_kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(pk),
            "ConsistentRead": True,
        }

        while True:
            response = self._table.query(**query_kwargs)
            items.extend(response.get("Items") or [])
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            query_kwargs["ExclusiveStartKey"] = last_key

        if not items:
            return None

        meta_item: dict[str, Any] | None = None
        prediction_items: list[dict[str, Any]] = []
        alert_items: list[dict[str, Any]] = []

        for raw_item in items:
            sk = str(raw_item.get("SK", ""))
            decoded = _from_dynamo_value(raw_item)
            if sk == "META":
                meta_item = decoded
            elif sk.startswith("PREDICTION#"):
                prediction_items.append(decoded)
            elif sk.startswith("ALERT#"):
                alert_items.append(decoded)

        prediction_items.sort(key=lambda item: str(item.get("SK", "")), reverse=True)
        alert_items.sort(key=lambda item: str(item.get("SK", "")))

        if meta_item is None and not prediction_items and not alert_items:
            return None

        return {
            "journey_id": _require_identifier(journey_id, "journey_id"),
            "meta": meta_item,
            "latest_prediction": prediction_items[0] if prediction_items else None,
            "alerts": alert_items,
        }
