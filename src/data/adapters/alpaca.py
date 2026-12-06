'''
src/data/adapters/alpaca.py

Anti-corruption layer for Alpaca. Alpaca's types stop here; everything leaving this file is a MarketBar.
alpaca-py is imported lazily so the rest of the system (and the tests) don't need it installed.

Historical REST + optional IEX websocket for 1-minute live bars.
'''
from __future__ import annotations

import logging
import queue
import threading
from datetime import datetime
from typing import Any, Sequence

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar

log = logging.getLogger(__name__)


def bar_from_alpaca(raw: Any, resolution: TimeResolution) -> MarketBar:
    '''Translates one alpaca.data.models.Bar (or anything with the same attributes) into a MarketBar'''
    return MarketBar(
        symbol=raw.symbol,
        timestamp=raw.timestamp,
        resolution=resolution,
        open=raw.open,
        high=raw.high,
        low=raw.low,
        close=raw.close,
        volume=raw.volume,
        vwap=getattr(raw, "vwap", None),
        trade_count=getattr(raw, "trade_count", None),
    )


class AlpacaDataFeed:
    '''
    Alpaca market feed: REST history + optional minute websocket (IEX).
    '''

    def __init__(
        self,
        api_key: str,
        secret_key: str,
        client: Any | None = None,
        *,
        feed: str | Any = "iex",
    ):
        from alpaca.data.enums import DataFeed
        if client is None:
            from alpaca.data.historical import StockHistoricalDataClient
            client = StockHistoricalDataClient(api_key, secret_key)
        self._api_key = api_key
        self._secret_key = secret_key
        self._client = client
        # StockDataStream requires a DataFeed enum (str has no .value).
        self._feed = feed if isinstance(feed, DataFeed) else DataFeed(str(feed).lower())
        self._inbox: queue.Queue[MarketBar] = queue.Queue()
        self._stream: Any | None = None
        self._thread: threading.Thread | None = None

    @staticmethod
    def _timeframe(resolution: TimeResolution) -> Any:
        from alpaca.data.timeframe import TimeFrame
        return {
            TimeResolution.MINUTE: TimeFrame.Minute,
            TimeResolution.HOURLY: TimeFrame.Hour,
            TimeResolution.DAILY: TimeFrame.Day,
        }[resolution]

    def get_historical_bars(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
    ) -> Sequence[MarketBar]:
        '''Fetches historical bars to warm up a strategy, oldest first'''
        from alpaca.data.requests import StockBarsRequest
        request = StockBarsRequest(
            symbol_or_symbols=symbol,
            start=start,
            end=end,
            timeframe=self._timeframe(timeframe),
            feed=self._feed,
        )
        raw_bars = self._client.get_stock_bars(request).data.get(symbol, [])
        bars = [bar_from_alpaca(b, timeframe) for b in raw_bars]
        return sorted(bars, key=lambda b: b.timestamp)

    async def _on_bar(self, raw: Any) -> None:
        try:
            self._inbox.put(bar_from_alpaca(raw, TimeResolution.MINUTE))
        except ValueError as exc:
            log.warning("dropped bad live bar from Alpaca: %s", exc)

    def start_stream(self, symbols: Sequence[str]) -> None:
        '''Subscribe to one-minute bars; stream runs on a background daemon thread.'''
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("stream already running")
        from alpaca.data.live import StockDataStream
        if self._stream is None:
            self._stream = StockDataStream(self._api_key, self._secret_key, feed=self._feed)
        self._stream.subscribe_bars(self._on_bar, *symbols)
        self._thread = threading.Thread(target=self._stream.run, name="alpaca-stream", daemon=True)
        self._thread.start()

    def stop_stream(self) -> None:
        if self._stream is not None:
            self._stream.stop()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def drain_live(self) -> list[MarketBar]:
        '''Non-blocking take of every bar waiting in the websocket inbox.'''
        bars: list[MarketBar] = []
        while True:
            try:
                bars.append(self._inbox.get_nowait())
            except queue.Empty:
                return bars
