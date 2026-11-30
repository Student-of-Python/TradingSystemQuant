'''
tests/unit/test_market_bar_event.py
'''
from datetime import datetime, timezone
from decimal import Decimal

from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import DataStaleEvent, MarketBarEvent
from src.data.domain.value import MarketBar

BAR = MarketBar(symbol="AAPL", timestamp=datetime(2026, 11, 3, tzinfo=timezone.utc),
                resolution=TimeResolution.DAILY,
                open=Decimal("100"), high=Decimal("105"), low=Decimal("99"),
                close=Decimal("104"), volume=Decimal("1000"))


def test_event_flows_through_router():
    router = EventRouter()
    seen = []
    router.subscribe(MarketBarEvent, seen.append)
    router.publish(MarketBarEvent(bar=BAR))
    router.dispatch_next()
    assert [e.bar for e in seen] == [BAR]


def test_stale_event_flows_through_router():
    router = EventRouter()
    seen = []
    router.subscribe(DataStaleEvent, seen.append)
    now = datetime(2026, 11, 30, 15, 5, tzinfo=timezone.utc)
    router.publish(DataStaleEvent(symbols=("AAPL",), last_bar_at=None, detected_at=now))
    router.dispatch_next()
    assert seen[0].symbols == ("AAPL",) and seen[0].detected_at == now
