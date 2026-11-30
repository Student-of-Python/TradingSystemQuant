'''
src/data/manager.py

Application service for the data context. Pulls bars from a provider (any adapter) and
publishes them to the router as events. Nobody calls into data directly (Decoupling Rule).

Backtest:
  warmup()   -> one HistoricalBarsEvent with all the history (strategies catch up in one go)
  replay()   -> one MarketBarEvent per bar, in time order (pretend it's live)

Paper / live trading:
  go_live()  -> start the stream, THEN warm up through now (no gap, no duplicates at the seam)
  pump()     -> call every tick of the runner's loop: publishes new live bars, drops duplicates,
                backfills bars missed during a disconnect, reports a quiet feed once (DataStaleEvent)
  stop()
'''
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from src.core.results import Result
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import DataStaleEvent, HistoricalBarsEvent, MarketBarEvent
from src.data.domain.value import MarketBar
from src.data.feed import MarketDataProvider
from src.data.market_hours import regular_hours

log = logging.getLogger(__name__)

LIVE_STEP = timedelta(minutes=1)     # live bars are one-minute bars


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DataManager:
    def __init__(self,
                 provider: MarketDataProvider,
                 router: EventRouter,
                 stream_symbols: Sequence[str] | None = None,
                 stale_after: timedelta | None = timedelta(minutes=5),
                 market_open: Callable[[datetime], bool] = regular_hours,
                 clock: Callable[[], datetime] = _utc_now):
        '''
        stale_after: publish DataStaleEvent when no live bar arrives for this long during market hours.
                     None turns the check off.
        market_open / clock: injectable so tests can control "is the market open" and "what time is it".
        '''
        self._provider = provider
        self._router = router
        self._stream_symbols = tuple(stream_symbols) if stream_symbols is not None else None
        self._stale_after = stale_after
        self._market_open = market_open
        self._clock = clock

        # live state
        self._streaming = False
        self._last_seen: dict[str, datetime] = {}   # newest bar timestamp published per symbol
        self._last_live_at: datetime | None = None  # wall-clock time the last live bar arrived
        self._watch_from: datetime | None = None    # when stale-watching started
        self._stale_reported = False

    # ---- history ----

    def _fetch(self,
               symbols: Sequence[str],
               start: datetime,
               end: datetime,
               timeframe: TimeResolution) -> Result[list[MarketBar]]:
        '''
        All symbols' bars merged by time. All-or-nothing: if any symbol fails, return that failure
        and publish nothing, so strategies never warm up on half the symbols.
        '''
        bars: list[MarketBar] = []
        for symbol in symbols:
            result = self._provider.get_historical_bars(symbol, start, end, timeframe)
            if not result.is_success:
                return result
            bars.extend(result.value)
        bars.sort(key=lambda b: (b.timestamp, b.symbol))
        return Result.successful(bars)

    def warmup(self,
               symbols: Sequence[str],
               start: datetime,
               end: datetime,
               timeframe: TimeResolution = TimeResolution.DAILY) -> Result[int]:
        '''
        Publishes one HistoricalBarsEvent carrying the full history, merged by time.
        Returns how many bars were loaded, or the provider's failure.
        '''
        fetched = self._fetch(symbols, start, end, timeframe)
        if not fetched.is_success:
            return fetched
        bars = fetched.value
        if bars:
            self._router.publish(HistoricalBarsEvent(bars=tuple(bars)))
        if timeframe is TimeResolution.MINUTE:
            # minute history is on the same grid as live bars: remember where it ends so pump()
            # can drop live bars that warmup already covered
            for bar in bars:
                self._last_seen[bar.symbol] = max(bar.timestamp, self._last_seen.get(bar.symbol, bar.timestamp))
        return Result.successful(len(bars))

    def replay(self,
               symbols: Sequence[str],
               start: datetime,
               end: datetime,
               timeframe: TimeResolution = TimeResolution.DAILY,
               after_each: Callable[[], None] | None = None) -> Result[int]:
        '''
        Backtest playback: publishes one MarketBarEvent per bar, oldest first.

        after_each runs after every bar. Pass the runner's drain function so each bar is fully
        handled (strategy -> risk -> execution) before the next one is published -- otherwise every
        bar sits in the queue at once and a strategy could react to bar 5 after bar 6 is already queued.
        '''
        fetched = self._fetch(symbols, start, end, timeframe)
        if not fetched.is_success:
            return fetched
        for bar in fetched.value:
            self._router.publish(MarketBarEvent(bar=bar))
            if after_each is not None:
                after_each()
        return Result.successful(len(fetched.value))

    # ---- live ----

    def go_live(self,
                warmup_start: datetime,
                timeframe: TimeResolution = TimeResolution.MINUTE) -> Result[int]:
        '''
        Paper/live startup with no gap and no duplicates at the seam:
          1. start the stream -- live bars start piling up in the adapter's inbox
          2. warm up from warmup_start through NOW
          3. later pump() calls drop any inbox bar warmup already covered

        Doing it the other way round (warmup, then start) loses every bar that closes in between.
        If warmup fails, the stream is stopped again and the failure is returned.
        '''
        self.start()
        result = self.warmup(self._stream_symbols, warmup_start, self._clock(), timeframe)
        if not result.is_success:
            self.stop()
        return result

    def start(self) -> None:
        '''Lifecycle (src/core/protocols.py). Prefer go_live() for paper/live trading.'''
        if self._stream_symbols is None:
            raise ValueError("pass stream_symbols to DataManager to start streaming")
        self._provider.start_stream(self._stream_symbols)
        self._streaming = True
        self._watch_from = self._clock()
        self._stale_reported = False

    def stop(self) -> None:
        self._provider.stop_stream()
        self._streaming = False

    def pump(self) -> int:
        '''
        Call on every tick of the runner's main loop. Moves live bars onto the router.

        For each new bar, per symbol:
          - at or before the last published bar  -> dropped (duplicate / already covered by warmup)
          - more than one minute after it, and the missing minutes were during market hours
                                                 -> fetch the missing bars from history first
                                                    (a disconnect happened; alpaca-py reconnected but lost them)
          - then publish it
        If nothing arrives for stale_after during market hours, publish DataStaleEvent once.

        Returns how many MarketBarEvents were published (backfilled ones included).
        '''
        now = self._clock()
        incoming = sorted(self._provider.drain_live(), key=lambda b: (b.timestamp, b.symbol))
        published = 0

        for bar in incoming:
            last = self._last_seen.get(bar.symbol)
            if last is not None and bar.timestamp <= last:
                continue
            if last is not None and bar.timestamp - last > LIVE_STEP and self._market_open(last + LIVE_STEP):
                published += self._backfill(bar.symbol, last + LIVE_STEP, bar.timestamp - LIVE_STEP)
            self._router.publish(MarketBarEvent(bar=bar))
            self._last_seen[bar.symbol] = bar.timestamp
            published += 1

        if incoming:
            self._last_live_at = now
            self._stale_reported = False
        else:
            self._check_stale(now)
        return published

    def _backfill(self, symbol: str, start: datetime, end: datetime) -> int:
        '''Publishes the bars missed between start and end (inclusive). A failed fetch is logged, not fatal.'''
        result = self._provider.get_historical_bars(symbol, start, end, TimeResolution.MINUTE)
        if not result.is_success:
            log.warning("could not backfill %s %s..%s: %s", symbol, start, end, result.error.msg)
            return 0
        count = 0
        for bar in result.value:
            if bar.timestamp > self._last_seen.get(bar.symbol, start - LIVE_STEP):
                self._router.publish(MarketBarEvent(bar=bar))
                self._last_seen[bar.symbol] = bar.timestamp
                count += 1
        return count

    def _check_stale(self, now: datetime) -> None:
        if not self._streaming or self._stale_after is None or self._stale_reported:
            return
        if not self._market_open(now):
            return
        quiet_since = self._last_live_at or self._watch_from
        if now - quiet_since >= self._stale_after:
            self._router.publish(DataStaleEvent(symbols=self._stream_symbols,
                                                last_bar_at=self._last_live_at,
                                                detected_at=now))
            self._stale_reported = True
