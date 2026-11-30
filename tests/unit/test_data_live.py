'''
tests/unit/test_data_live.py -- DataManager's paper/live path: go_live, pump, backfill, stale feed
'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from src.core.results import Error, Result
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import DataStaleEvent, HistoricalBarsEvent, MarketBarEvent
from src.data.domain.value import MarketBar
from src.data.manager import DataManager

OPEN_DAY = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)   # Monday 10:00 am New York


def bar(symbol, minute, day=OPEN_DAY):
    return MarketBar(symbol=symbol, timestamp=day + timedelta(minutes=minute),
                     resolution=TimeResolution.MINUTE,
                     open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
                     close=Decimal("100.5"), volume=Decimal("10"))


class LiveProvider:
    '''Fake provider: history comes from `history`, live bars are whatever the test puts in `inbox`'''
    def __init__(self, history=(), fail_history=False):
        self.history = list(history)
        self.fail_history = fail_history
        self.inbox = []
        self.log = []          # order of calls, to check go_live starts the stream first
        self.history_calls = []

    def get_historical_bars(self, symbol, start, end, timeframe=TimeResolution.DAILY):
        self.log.append("history")
        self.history_calls.append((symbol, start, end, timeframe))
        if self.fail_history:
            return Result.failure(Error.connection_failed("down", None))
        return Result.successful(tuple(b for b in self.history
                                       if b.symbol == symbol and start <= b.timestamp <= end))

    def start_stream(self, symbols):
        self.log.append("start")

    def stop_stream(self):
        self.log.append("stop")

    def drain_live(self):
        bars, self.inbox = self.inbox, []
        return bars


class Clock:
    def __init__(self, now): self.now = now
    def __call__(self): return self.now


def make(provider, symbols=("AAPL",), clock=None, market_open=lambda t: True, stale_after=timedelta(minutes=5)):
    router = EventRouter()
    seen = []
    for t in (MarketBarEvent, HistoricalBarsEvent, DataStaleEvent):
        router.subscribe(t, seen.append)
    manager = DataManager(provider, router, stream_symbols=symbols, stale_after=stale_after,
                          market_open=market_open, clock=clock or Clock(OPEN_DAY + timedelta(minutes=30)))
    return manager, router, seen


def drain(router):
    while router._queue:
        router.dispatch_next()


def live_bars(seen):
    return [(e.bar.symbol, int((e.bar.timestamp - OPEN_DAY).total_seconds() // 60))
            for e in seen if isinstance(e, MarketBarEvent)]


# ---- go_live: the warmup-to-live seam ----

def test_go_live_starts_stream_before_fetching_history():
    provider = LiveProvider(history=[bar("AAPL", 0)])
    manager, router, _ = make(provider)
    assert manager.go_live(OPEN_DAY).is_success
    assert provider.log[:2] == ["start", "history"]


def test_go_live_warms_up_through_now_with_minute_bars():
    clock = Clock(OPEN_DAY + timedelta(minutes=30))
    provider = LiveProvider(history=[bar("AAPL", 0), bar("AAPL", 1)])
    manager, router, seen = make(provider, clock=clock)
    manager.go_live(OPEN_DAY)
    drain(router)
    [_, start, end, timeframe] = provider.history_calls[0]
    assert (start, end, timeframe) == (OPEN_DAY, clock.now, TimeResolution.MINUTE)
    [warm] = [e for e in seen if isinstance(e, HistoricalBarsEvent)]
    assert len(warm.bars) == 2


def test_live_bars_already_covered_by_warmup_are_dropped():
    provider = LiveProvider(history=[bar("AAPL", 0), bar("AAPL", 1), bar("AAPL", 2)])
    manager, router, seen = make(provider)
    manager.go_live(OPEN_DAY)
    provider.inbox = [bar("AAPL", 1), bar("AAPL", 2), bar("AAPL", 3)]   # overlap at the seam
    assert manager.pump() == 1
    drain(router)
    assert live_bars(seen) == [("AAPL", 3)]


def test_go_live_failure_stops_the_stream():
    provider = LiveProvider(fail_history=True)
    manager, _, _ = make(provider)
    result = manager.go_live(OPEN_DAY)
    assert not result.is_success
    assert provider.log == ["start", "history", "stop"]


# ---- pump ----

def test_pump_publishes_in_time_order_across_symbols():
    provider = LiveProvider()
    manager, router, seen = make(provider, symbols=("AAPL", "MSFT"))
    manager.start()
    provider.inbox = [bar("MSFT", 1), bar("AAPL", 1), bar("AAPL", 0), bar("MSFT", 0)]
    assert manager.pump() == 4
    drain(router)
    assert live_bars(seen) == [("AAPL", 0), ("MSFT", 0), ("AAPL", 1), ("MSFT", 1)]


def test_pump_drops_duplicates_and_late_bars():
    provider = LiveProvider()
    manager, router, seen = make(provider)
    manager.start()
    provider.inbox = [bar("AAPL", 5)]
    manager.pump()
    provider.inbox = [bar("AAPL", 5), bar("AAPL", 4)]
    assert manager.pump() == 0


def test_pump_with_empty_inbox_publishes_nothing():
    manager, router, seen = make(LiveProvider())
    manager.start()
    assert manager.pump() == 0
    drain(router)
    assert seen == []


# ---- backfill after a disconnect ----

def test_gap_during_market_hours_is_backfilled_before_the_new_bar():
    provider = LiveProvider(history=[bar("AAPL", 11), bar("AAPL", 12), bar("AAPL", 13)])
    manager, router, seen = make(provider)
    manager.start()
    provider.inbox = [bar("AAPL", 10)]
    manager.pump()
    provider.inbox = [bar("AAPL", 14)]                     # 11, 12, 13 lost while reconnecting
    assert manager.pump() == 4
    drain(router)
    assert live_bars(seen) == [("AAPL", 10), ("AAPL", 11), ("AAPL", 12), ("AAPL", 13), ("AAPL", 14)]
    [(_, start, end, tf)] = [c for c in provider.history_calls]
    assert (start, end, tf) == (OPEN_DAY + timedelta(minutes=11), OPEN_DAY + timedelta(minutes=13), TimeResolution.MINUTE)


def test_overnight_gap_is_not_backfilled():
    provider = LiveProvider()
    is_open = lambda t: False          # the minute after the last bar was outside market hours
    manager, router, seen = make(provider, market_open=is_open)
    manager.start()
    provider.inbox = [bar("AAPL", 0)]
    manager.pump()
    provider.inbox = [bar("AAPL", 0, day=OPEN_DAY + timedelta(days=1))]
    manager.pump()
    assert provider.history_calls == []


def test_failed_backfill_still_publishes_the_new_bar():
    provider = LiveProvider(fail_history=True)
    manager, router, seen = make(provider)
    manager.start()
    provider.inbox = [bar("AAPL", 10)]
    manager.pump()
    provider.inbox = [bar("AAPL", 14)]
    assert manager.pump() == 1
    drain(router)
    assert live_bars(seen) == [("AAPL", 10), ("AAPL", 14)]


# ---- stale feed ----

def stale_events(seen):
    return [e for e in seen if isinstance(e, DataStaleEvent)]


def test_quiet_feed_during_market_hours_reports_stale_once():
    clock = Clock(OPEN_DAY)
    provider = LiveProvider()
    manager, router, seen = make(provider, symbols=("AAPL", "MSFT"), clock=clock)
    manager.start()
    provider.inbox = [bar("AAPL", 0)]
    manager.pump()
    clock.now = OPEN_DAY + timedelta(minutes=4)
    manager.pump()
    drain(router)
    assert stale_events(seen) == []
    clock.now = OPEN_DAY + timedelta(minutes=5)
    manager.pump()
    clock.now = OPEN_DAY + timedelta(minutes=9)
    manager.pump()                                          # still quiet: not reported again
    drain(router)
    [event] = stale_events(seen)
    assert event.symbols == ("AAPL", "MSFT")
    assert event.last_bar_at == OPEN_DAY
    assert event.detected_at == OPEN_DAY + timedelta(minutes=5)


def test_stale_resets_after_bars_resume():
    clock = Clock(OPEN_DAY)
    provider = LiveProvider()
    manager, router, seen = make(provider, clock=clock)
    manager.start()
    clock.now = OPEN_DAY + timedelta(minutes=5)
    manager.pump()                                          # never got a bar: stale
    provider.inbox = [bar("AAPL", 6)]
    clock.now = OPEN_DAY + timedelta(minutes=6)
    manager.pump()                                          # resumed
    clock.now = OPEN_DAY + timedelta(minutes=11)
    manager.pump()                                          # quiet again: reported again
    drain(router)
    assert len(stale_events(seen)) == 2
    assert stale_events(seen)[0].last_bar_at is None


def test_no_stale_outside_market_hours():
    clock = Clock(OPEN_DAY)
    manager, router, seen = make(LiveProvider(), clock=clock, market_open=lambda t: False)
    manager.start()
    clock.now = OPEN_DAY + timedelta(hours=3)
    manager.pump()
    drain(router)
    assert stale_events(seen) == []


def test_no_stale_when_not_streaming_or_turned_off():
    clock = Clock(OPEN_DAY)
    manager, router, seen = make(LiveProvider(), clock=clock)
    clock.now = OPEN_DAY + timedelta(hours=1)
    manager.pump()                                          # never started
    manager2, router2, seen2 = make(LiveProvider(), clock=clock, stale_after=None)
    manager2.start()
    clock.now = OPEN_DAY + timedelta(hours=2)
    manager2.pump()
    drain(router); drain(router2)
    assert stale_events(seen) == [] and stale_events(seen2) == []


def test_stop_ends_stale_watching():
    clock = Clock(OPEN_DAY)
    provider = LiveProvider()
    manager, router, seen = make(provider, clock=clock)
    manager.start()
    manager.stop()
    clock.now = OPEN_DAY + timedelta(hours=1)
    manager.pump()
    drain(router)
    assert stale_events(seen) == [] and provider.log == ["start", "stop"]
