'''
tests/unit/test_data_manager.py
'''
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from src.core.results import Error, ErrorCode, Result
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import HistoricalBarsEvent, MarketBarEvent
from src.data.domain.value import MarketBar
from src.data.manager import DataManager


def bar(symbol, day):
    return MarketBar(symbol=symbol, timestamp=datetime(2026, 11, day, tzinfo=timezone.utc),
                     resolution=TimeResolution.DAILY,
                     open=Decimal("100"), high=Decimal("105"), low=Decimal("99"),
                     close=Decimal("104"), volume=Decimal("1000"))


class FakeProvider:
    '''Stands in for any adapter -- the manager only knows the MarketDataProvider protocol'''
    def __init__(self, bars):
        self.bars = bars
        self.calls = []
        self.streamed_symbols = None
        self.stopped = False

    def get_historical_bars(self, symbol, start, end, timeframe=TimeResolution.DAILY):
        self.calls.append((symbol, timeframe))
        return Result.successful(tuple(b for b in self.bars if b.symbol == symbol))

    def start_stream(self, symbols):
        self.streamed_symbols = tuple(symbols)

    def stop_stream(self):
        self.stopped = True


def drain(router, event_type=HistoricalBarsEvent):
    seen = []
    router.subscribe(event_type, seen.append)
    while router._queue:
        router.dispatch_next()
    return seen


START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 11, 30, tzinfo=timezone.utc)


def test_warmup_publishes_one_history_event():
    router = EventRouter()
    provider = FakeProvider([bar("AAPL", 3), bar("AAPL", 4)])
    result = DataManager(provider, router).warmup(["AAPL"], START, END)
    assert result.is_success and result.value == 2
    events = drain(router)
    assert len(events) == 1
    assert events[0].bars == (bar("AAPL", 3), bar("AAPL", 4))


def test_warmup_interleaves_symbols_by_time():
    router = EventRouter()
    provider = FakeProvider([bar("AAPL", 3), bar("AAPL", 4), bar("MSFT", 3), bar("MSFT", 4)])
    DataManager(provider, router).warmup(["MSFT", "AAPL"], START, END)
    [event] = drain(router)
    order = [(b.symbol, b.timestamp.day) for b in event.bars]
    assert order == [("AAPL", 3), ("MSFT", 3), ("AAPL", 4), ("MSFT", 4)]


def test_warmup_passes_timeframe_through():
    provider = FakeProvider([])
    DataManager(provider, EventRouter()).warmup(["AAPL"], START, END, TimeResolution.MINUTE)
    assert provider.calls == [("AAPL", TimeResolution.MINUTE)]


def test_warmup_with_no_data_publishes_nothing():
    router = EventRouter()
    assert DataManager(FakeProvider([]), router).warmup(["AAPL"], START, END).value == 0
    assert drain(router) == []


def test_start_uses_configured_stream_symbols():
    provider = FakeProvider([])
    DataManager(provider, EventRouter(), stream_symbols=["AAPL"]).start()
    assert provider.streamed_symbols == ("AAPL",)


def test_start_requires_symbols():
    with pytest.raises(ValueError, match="stream_symbols"):
        DataManager(FakeProvider([]), EventRouter()).start()


class FailingProvider(FakeProvider):
    '''AAPL works, MSFT fails -- like Alpaca timing out halfway through'''
    def get_historical_bars(self, symbol, start, end, timeframe=TimeResolution.DAILY):
        if symbol == "MSFT":
            return Result.failure(Error.connection_failed("timeout", {"symbol": symbol}))
        return super().get_historical_bars(symbol, start, end, timeframe)


def test_warmup_failure_is_returned_and_nothing_is_published():
    router = EventRouter()
    result = DataManager(FailingProvider([bar("AAPL", 3)]), router).warmup(["AAPL", "MSFT"], START, END)
    assert not result.is_success
    assert result.error.code == ErrorCode.CONNECTION_FAILURE
    assert drain(router) == []


# ---- replay ----

def test_replay_publishes_one_event_per_bar_in_time_order():
    router = EventRouter()
    provider = FakeProvider([bar("MSFT", 4), bar("AAPL", 4), bar("AAPL", 3), bar("MSFT", 3)])
    result = DataManager(provider, router).replay(["AAPL", "MSFT"], START, END)
    assert result.value == 4
    order = [(e.bar.symbol, e.bar.timestamp.day) for e in drain(router, MarketBarEvent)]
    assert order == [("AAPL", 3), ("MSFT", 3), ("AAPL", 4), ("MSFT", 4)]


def test_replay_runs_after_each_once_per_bar_with_only_that_bar_queued():
    router = EventRouter()
    queue_sizes = []
    def after_each():
        queue_sizes.append(len(router._queue))
        router._queue.clear()   # stand-in for the runner draining the router
    DataManager(FakeProvider([bar("AAPL", 3), bar("AAPL", 4), bar("AAPL", 5)]), router) \
        .replay(["AAPL"], START, END, after_each=after_each)
    assert queue_sizes == [1, 1, 1]


def test_replay_failure_publishes_nothing():
    router = EventRouter()
    result = DataManager(FailingProvider([bar("AAPL", 3)]), router).replay(["AAPL", "MSFT"], START, END)
    assert not result.is_success
    assert drain(router, MarketBarEvent) == []


def test_replay_does_not_publish_warmup_event():
    router = EventRouter()
    DataManager(FakeProvider([bar("AAPL", 3)]), router).replay(["AAPL"], START, END)
    assert drain(router, HistoricalBarsEvent) == []
