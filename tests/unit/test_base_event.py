from dataclasses import FrozenInstanceError
from datetime import timezone
import uuid
import pytest

from src.core.base_event import BaseEvent


def test_base_event_defaults_and_immutability() -> None:
    e1 = BaseEvent()
    e2 = BaseEvent()

    assert isinstance(e1.event_id, uuid.UUID)
    assert e1.event_id != e2.event_id
    assert e1.created_at.tzinfo == timezone.utc
    assert e1.event_tag == f"BaseEvent_{e1.event_id}"

    with pytest.raises(FrozenInstanceError):
        e1.event_id = uuid.uuid4()  # type: ignore[misc]
