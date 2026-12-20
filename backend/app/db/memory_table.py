"""Process-local stand-in for a boto3 DynamoDB ``Table`` (local dev and tests).

Supports the calls ``JourneyRepository`` makes: ``put_item``, ``get_item`` and
``query`` with a ``PK = x`` condition, optionally ``AND SK begins_with y``,
plus ``ScanIndexForward``, ``Limit`` and ``ExclusiveStartKey`` paging.
It reads conditions through the public ``get_expression()`` API.
"""

from __future__ import annotations

from decimal import Decimal
import threading
from typing import Any

from botocore.exceptions import ClientError


def clone_item(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: clone_item(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clone_item(v) for v in value]
    if isinstance(value, Decimal):
        return Decimal(str(value))
    return value


def _conditions(expression: Any) -> list[tuple[str, str, Any]]:
    """Flatten a boto3 key condition into ``(operator, key_name, value)`` triples."""
    parts = expression.get_expression()
    operator = parts["operator"]
    left, right = parts["values"]
    if operator == "AND":
        return _conditions(left) + _conditions(right)
    return [(operator, left.name, right)]


class InMemoryTable:
    name = "local-in-memory-journeys"

    def __init__(self, name: str | None = None, page_size: int = 100) -> None:
        if name:
            self.name = name
        self.page_size = page_size
        self.items: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self.items.clear()

    def put_item(self, *, Item: dict[str, Any]) -> dict[str, Any]:
        stored = clone_item(Item)
        with self._lock:
            self.items[(stored["PK"], stored["SK"])] = stored
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def get_item(self, *, Key: dict[str, str], ConsistentRead: bool = False) -> dict[str, Any]:
        del ConsistentRead
        with self._lock:
            item = self.items.get((Key["PK"], Key["SK"]))
            return {"Item": clone_item(item)} if item is not None else {}

    def delete_item(
        self,
        *,
        Key: dict[str, str],
        ConditionExpression: Any | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            key = (Key["PK"], Key["SK"])
            if ConditionExpression is not None:
                if ConditionExpression != "attribute_exists(PK)":
                    raise NotImplementedError(
                        f"Unsupported ConditionExpression {ConditionExpression!r}"
                    )
                if key not in self.items:
                    raise ClientError(
                        {
                            "Error": {
                                "Code": "ConditionalCheckFailedException",
                                "Message": "The conditional request failed",
                            }
                        },
                        "DeleteItem",
                    )
            self.items.pop(key, None)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def update_item(
        self,
        *,
        Key: dict[str, str],
        UpdateExpression: str,
        ConditionExpression: Any | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
        ReturnValues: str = "NONE",
    ) -> dict[str, Any]:
        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        with self._lock:
            key = (Key["PK"], Key["SK"])
            if ConditionExpression is not None:
                if ConditionExpression != "attribute_exists(PK)":
                    raise NotImplementedError(
                        f"Unsupported ConditionExpression {ConditionExpression!r}"
                    )
                if key not in self.items:
                    raise ClientError(
                        {
                            "Error": {
                                "Code": "ConditionalCheckFailedException",
                                "Message": "The conditional request failed",
                            }
                        },
                        "UpdateItem",
                    )
            item = self.items[key]
            expr = UpdateExpression.strip()
            if not expr.upper().startswith("SET "):
                raise NotImplementedError(f"Unsupported UpdateExpression {UpdateExpression!r}")
            assignments = [part.strip() for part in expr[4:].split(",") if part.strip()]
            for assign in assignments:
                lhs, rhs = [x.strip() for x in assign.split("=", 1)]
                val = clone_item(values[rhs])
                segs = [names.get(s, s) for s in lhs.split(".")]
                target: dict[str, Any] = item
                for seg in segs[:-1]:
                    child = target.get(seg)
                    if not isinstance(child, dict):
                        child = {}
                        target[seg] = child
                    target = child
                target[segs[-1]] = val
            out_item = clone_item(item)
        if ReturnValues == "ALL_NEW":
            return {"Attributes": out_item, "ResponseMetadata": {"HTTPStatusCode": 200}}
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def query(
        self,
        *,
        KeyConditionExpression: Any,
        ConsistentRead: bool = False,
        ExclusiveStartKey: dict[str, str] | None = None,
        ScanIndexForward: bool = True,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        del ConsistentRead
        pk_value: str | None = None
        sk_prefix: str | None = None
        for operator, key_name, value in _conditions(KeyConditionExpression):
            if key_name == "PK" and operator == "=":
                pk_value = value
            elif key_name == "SK" and operator == "begins_with":
                sk_prefix = value
            else:
                raise NotImplementedError(f"Unsupported condition {operator} on {key_name}")
        if pk_value is None:
            raise NotImplementedError("query requires a PK equality condition")

        with self._lock:
            matching = [
                clone_item(item)
                for (pk, sk), item in sorted(self.items.items(), key=lambda e: e[0][1])
                if pk == pk_value and (sk_prefix is None or sk.startswith(sk_prefix))
            ]
        if not ScanIndexForward:
            matching.reverse()

        start = 0
        if ExclusiveStartKey is not None:
            for idx, item in enumerate(matching):
                if (item["PK"], item["SK"]) == (ExclusiveStartKey["PK"], ExclusiveStartKey["SK"]):
                    start = idx + 1
                    break

        size = self.page_size if Limit is None else min(self.page_size, Limit)
        page = matching[start : start + size]
        response: dict[str, Any] = {"Items": page, "Count": len(page)}
        if page and start + size < len(matching):
            response["LastEvaluatedKey"] = {"PK": page[-1]["PK"], "SK": page[-1]["SK"]}
        return response
