'''
tests/unit/test_market_hours.py
'''
from datetime import datetime, timezone

import pytest

from src.data.market_hours import regular_hours


@pytest.mark.parametrize("utc, expected", [
    (datetime(2026, 11, 30, 14, 29, tzinfo=timezone.utc), False),  # 9:29 am EST, before open
    (datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc), True),   # 9:30 am EST, open
    (datetime(2026, 11, 30, 20, 59, tzinfo=timezone.utc), True),   # 3:59 pm EST
    (datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc), False),   # 4:00 pm EST, closed
    (datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc), False),   # Saturday
    (datetime(2026, 7, 1, 13, 30, tzinfo=timezone.utc), True),     # 9:30 am EDT: summer offset is -4, not -5
    (datetime(2026, 7, 1, 20, 0, tzinfo=timezone.utc), False),     # 4:00 pm EDT
])
def test_regular_hours(utc, expected):
    assert regular_hours(utc) is expected
