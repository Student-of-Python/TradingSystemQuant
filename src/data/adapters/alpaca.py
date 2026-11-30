'''
src/data/adapters/alpaca.py

Anti-corruption layer for Alpaca. Alpaca's types and threads stop here; everything leaving this file
is a MarketBar (or an Error).

Live streaming, in one picture:

  Alpaca's thread:  websocket -> _on_bar() -> translate -> inbox (queue.Queue)
  main thread:                                             inbox -> drain_live() -> DataManager.pump()

The router is single-threaded, so Alpaca's thread never touches it. The queue is the only thing
both threads share, and queue.Queue is safe to use from two threads at once.
'''
import logging
import queue
import threading
from datetime import datetime
from typing import Any, ClassVar, Sequence

from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.live import StockDataStream
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from src.core.results import Error, ErrorCode, Result
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar

log = logging.getLogger(__name__)


class AlpacaDataFeed:
    '''
    Alpaca market feed: historical bars + live one-minute bars.
    Wrap it in CachedDataFeed to avoid re-downloading the same history.

    adjustment: SPLIT by default, so a stock split doesn't look like a crash in history.
    feed: IEX by default (the free tier) and used for BOTH history and live, so volumes
          don't jump when warmup hands over to live data.
    '''
    _TIMEFRAMES: ClassVar[dict[TimeResolution, TimeFrame]] = {
        TimeResolution.MINUTE: TimeFrame.Minute,
        TimeResolution.HOURLY: TimeFrame.Hour,
        TimeResolution.DAILY: TimeFrame.Day,
    }

    def __init__(self,
                 api_key: str,
                 secret_key: str,
                 client: Any | None = None,
                 stream: Any | None = None,
                 adjustment: Adjustment = Adjustment.SPLIT,
                 feed: DataFeed = DataFeed.IEX):
        if client is None:
            client = StockHistoricalDataClient(api_key, secret_key)
        self._client = client
        self._api_key = api_key
        self._secret_key = secret_key
        self._stream = stream                     # built on first start_stream() unless a test passes a fake
        self._adjustment = adjustment
        self._feed = feed
        self._inbox: queue.Queue[MarketBar] = queue.Queue()
        self._thread: threading.Thread | None = None

    @property
    def cache_tag(self) -> str:
        '''Read by CachedDataFeed so raw and split-adjusted prices never share a cache file'''
        return f"{self._feed.value}-{self._adjustment.value}"

    @staticmethod
    def bar_from_alpaca(raw: Any, resolution: TimeResolution) -> MarketBar:
        '''Translates one alpaca.data.models.Bar into a MarketBar. Raises ValueError on bad data.'''
        return MarketBar.from_dict({
            "symbol": raw.symbol,
            "timestamp": raw.timestamp,
            "resolution": resolution,
            "open": raw.open,
            "high": raw.high,
            "low": raw.low,
            "close": raw.close,
            "volume": raw.volume,
            "vwap": getattr(raw, "vwap", None),
            "trade_count": getattr(raw, "trade_count", None),
        })

    # ---- history ----

    def get_historical_bars(self,
                            symbol: str,
                            start: datetime,
                            end: datetime,
                            timeframe: TimeResolution = TimeResolution.DAILY) -> Result[tuple[MarketBar, ...]]:
        '''Fetches historical bars, oldest first'''
        details = {"symbol": symbol, "start": start.isoformat(), "end": end.isoformat(), "timeframe": timeframe.value}
        request = StockBarsRequest(
            symbol_or_symbols=symbol,
            start=start,
            end=end,
            timeframe=self._TIMEFRAMES[timeframe],
            adjustment=self._adjustment,
            feed=self._feed,
        )
        try:
            raw_bars = self._client.get_stock_bars(request).data.get(symbol, [])
        except Exception as e:
            # network down, bad keys, rate limit... Alpaca raises a few different types, all mean "couldn't get data"
            return Result.failure(Error.connection_failed(f"Alpaca request failed: {e}", details))

        try:
            bars = [self.bar_from_alpaca(b, timeframe) for b in raw_bars]
        except ValueError as e:
            return Result.failure(Error(code=ErrorCode.INVALID_DATA, msg=f"Alpaca sent a bad bar: {e}", details=details))

        return Result.successful(tuple(sorted(bars, key=lambda b: b.timestamp)))

    # ---- live ----

    async def _on_bar(self, raw: Any) -> None:
        '''Runs on Alpaca's thread. Only translates and queues; never touches the router.'''
        try:
            self._inbox.put(self.bar_from_alpaca(raw, TimeResolution.MINUTE))
        except ValueError as e:
            # a bad live bar is dropped, not crashed on: crashing here would kill the stream thread
            log.warning("dropped bad live bar from Alpaca: %s", e)

    def start_stream(self, symbols: Sequence[str]) -> None:
        '''Subscribes to one-minute bars and runs Alpaca's stream on a background thread'''
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("stream already running")
        if self._stream is None:
            self._stream = StockDataStream(self._api_key, self._secret_key, feed=self._feed)
        self._stream.subscribe_bars(self._on_bar, *symbols)
        # stream.run() blocks forever (it runs its own event loop), so it needs its own thread.
        # daemon=True: this thread won't keep the program alive after the main thread exits.
        # alpaca-py reconnects by itself after a drop; DataManager.pump() backfills what was missed.
        self._thread = threading.Thread(target=self._stream.run, name="alpaca-stream", daemon=True)
        self._thread.start()

    def stop_stream(self) -> None:
        if self._stream is not None:
            self._stream.stop()        # alpaca-py: safe to call from any thread
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def drain_live(self) -> list[MarketBar]:
        '''Called on the main thread. Takes everything waiting in the inbox without blocking.'''
        bars = []
        while True:
            try:
                bars.append(self._inbox.get_nowait())
            except queue.Empty:
                return bars
