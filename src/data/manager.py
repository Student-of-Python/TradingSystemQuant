'''
src/data/manager.py

Application service for the data context. Pulls bars from a provider (any adapter) and
publishes them to the router as MarketBarEvents. Nobody calls into data directly (Decoupling Rule).
'''
from collections.abc import Iterable, Sequence
from datetime import datetime

from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.data.feed import MarketDataProvider


class DataManager:
    def __init__(self, provider: MarketDataProvider, router: EventRouter):
        self._provider = provider
        self._router = router

    def load_bars(
        self,
        symbols: Sequence[str],
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
    ) -> list[MarketBar]:
        '''
        Fetches history for every symbol and interleaves bars chronologically by (timestamp, symbol).
        Does not publish onto the router.
        '''
        if start > end:
            raise ValueError(f"start ({start}) must be <= end ({end}).")
        bars: list[MarketBar] = []
        for symbol in symbols:
            bars.extend(self._provider.get_historical_bars(symbol, start, end, timeframe))
        bars.sort(key=lambda b: (b.timestamp, b.symbol))
        return bars

    def publish_bars(self, bars: Iterable[MarketBar]) -> int:
        '''Wraps bars as MarketBarEvents and publishes them onto the router.'''
        events = [MarketBarEvent(bar=b) for b in bars]
        if events:
            self._router.publish(*events)
        return len(events)

    def warmup(
        self,
        symbols: Sequence[str],
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
    ) -> int:
        '''
        Fetches history for every symbol and publishes one MarketBarEvent per bar.
        Bars from all symbols are merged by timestamp, so subscribers see time move forward
        the same way it would live (AAPL 9:30, MSFT 9:30, AAPL 9:31...), not all of AAPL then all of MSFT.
        Returns how many events were published.
        '''
        bars = self.load_bars(symbols, start, end, timeframe)
        return self.publish_bars(bars)

    # Lifecycle (src/core/protocols.py) -- live streaming isn't built yet, adapters raise NotImplementedError
    def start(self, symbols: Sequence[str]) -> None:
        self._provider.start_stream(symbols)

    def stop(self) -> None:
        self._provider.stop_stream()
