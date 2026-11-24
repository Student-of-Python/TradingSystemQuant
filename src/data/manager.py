'''
src/data/manager.py

Application service for the data context. Pulls bars from a provider (any adapter) and
publishes them to the router as events. Nobody calls into data directly (Decoupling Rule).

  warmup()  -> one HistoricalBarsEvent with all the history (strategies catch up in one go)
  replay()  -> one MarketBarEvent per bar, in time order (backtest: pretend it's live)
'''
from datetime import datetime
from typing import Callable, Sequence

from src.core.results import Result
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import HistoricalBarsEvent, MarketBarEvent
from src.data.domain.value import MarketBar
from src.data.feed import MarketDataProvider


class DataManager:
    def __init__(self,
                 provider: MarketDataProvider,
                 router: EventRouter,
                 stream_symbols: Sequence[str] | None = None):
        self._provider = provider
        self._router = router
        self._stream_symbols = tuple(stream_symbols) if stream_symbols is not None else None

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

    # Lifecycle (src/core/protocols.py): start/stop take no arguments.
    # Live streaming isn't built yet, so adapters raise NotImplementedError.
    def start(self) -> None:
        if self._stream_symbols is None:
            raise ValueError("pass stream_symbols to DataManager to start streaming")
        self._provider.start_stream(self._stream_symbols)

    def stop(self) -> None:
        self._provider.stop_stream()
