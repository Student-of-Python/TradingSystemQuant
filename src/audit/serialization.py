from abc import ABC
from collections.abc import Mapping, Sequence, Set as AbstractSet
import dataclasses
from dataclasses import is_dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from functools import singledispatch
import json
from typing import Any
from uuid import UUID
import math

from src.core.base_event import BaseEvent


#Type hinted dataclass
class Dataclass(ABC):
    @classmethod
    def __subclasshook__(cls, C: type) -> bool:
        return is_dataclass(C)


@singledispatch
def process(val: Any) -> Any:
    """Fallback for unmatched types."""
    return str(val)


@process.register(str)
@process.register(int)
@process.register(type(None))
def _(val: str | int | None) -> str | int | None:
    return val


@process.register(float)
def _(val: float) -> float | str:
    return val if math.isfinite(val) else str(val)


@process.register(bytes)
def _(val: bytes) -> str:
    return val.decode("utf-8", errors="replace")


@process.register(Decimal)
@process.register(UUID)
def _(val: Decimal | UUID) -> str:
    return str(val)


@process.register(datetime)
def _(val: datetime) -> str:
    if val.tzinfo is None:
        raise ValueError(f"Unknown datetime timezone info not allowed in serialization: {val!r}")
    return val.astimezone(timezone.utc).isoformat()


@process.register(Enum)
def _(val: Enum) -> Any:
    return process(val.value)


@process.register(Dataclass)
def _(val: Any) -> dict[str, Any]:
    return {
        f.name: process(getattr(val, f.name))
        for f in dataclasses.fields(val)
    }


@process.register(Mapping)
def _(val: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(k): process(v) for k, v in val.items()}


@process.register(Sequence)
@process.register(AbstractSet)
def _(val: Sequence[Any] | AbstractSet[Any]) -> list[Any]:
    return [process(item) for item in val]


def serialize_event(event: BaseEvent) -> str:
    """Serialize a BaseEvent"""
    excluded = {"event_id", "created_at"}
    payload = {
        f.name: process(getattr(event, f.name))
        for f in dataclasses.fields(event)
        if f.name not in excluded
    }

    envelope = {
        "event_id": process(event.event_id),
        "event_tag": process(event.event_tag),
        "created_at": process(event.created_at),
        "event_type": type(event).__name__,
        "payload": payload,
    }
    return json.dumps(envelope, allow_nan=False)