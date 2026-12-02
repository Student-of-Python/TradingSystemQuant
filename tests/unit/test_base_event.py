from dataclasses import FrozenInstanceError, dataclass
from datetime import datetime, timedelta, timezone
import uuid

import pytest

from src.core.base_event import BaseEvent


@dataclass(frozen=True)
class ToySensorTriggered(BaseEvent):
    zone: str


def test_base_event_defaults_and_utc_timestamp() -> None:
    before = datetime.now(timezone.utc)
    e1 = BaseEvent()
    e2 = BaseEvent()
    after = datetime.now(timezone.utc)

    assert isinstance(e1.event_id, uuid.UUID)
    assert e1.event_id != e2.event_id
    assert e1.created_at.tzinfo == timezone.utc
    assert before - timedelta(seconds=1) <= e1.created_at <= after + timedelta(seconds=1)
    assert e1.event_tag == f"BaseEvent_{e1.event_id}"


def test_base_event_is_frozen_and_rejects_new_attributes() -> None:
    event = BaseEvent()

    with pytest.raises(FrozenInstanceError):
        event.event_id = uuid.uuid4()  # type: ignore[misc]

    with pytest.raises((FrozenInstanceError, AttributeError)):
        event.extra = "tamper"  # type: ignore[attr-defined]


def test_subclass_event_tag_and_set_deduplication() -> None:
    shared_id = uuid.uuid4()
    ts = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    a = ToySensorTriggered(event_id=shared_id, created_at=ts, zone="north")
    b = ToySensorTriggered(event_id=shared_id, created_at=ts, zone="north")

    assert a.event_tag == f"ToySensorTriggered_{shared_id}"
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1
