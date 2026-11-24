'''
src/data/adapters/alpaca.py

Anti-corruption layer for Alpaca. Alpaca's types stop here; everything leaving this file is a MarketBar.
'''
from datetime import datetime
from typing import Any, ClassVar, Sequence

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from src.core.results import Error, ErrorCode, Result
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar


class AlpacaDataFeed:
    '''
    Alpaca market feed. Historical only for now.
    Wrap it in CachedDataFeed to avoid re-downloading the same history.
    '''
    _TIMEFRAMES: ClassVar[dict[TimeResolution, TimeFrame]] = {
        TimeResolution.MINUTE: TimeFrame.Minute,
        TimeResolution.HOURLY: TimeFrame.Hour,
        TimeResolution.DAILY: TimeFrame.Day,
    }

    def __init__(self, api_key: str, secret_key: str, client: Any | None = None):
        if client is None:
            client = StockHistoricalDataClient(api_key, secret_key)
        self._client = client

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

    def start_stream(self, symbols: Sequence[str]) -> None:
        raise NotImplementedError("live streaming not built yet")

    def stop_stream(self) -> None:
        raise NotImplementedError("live streaming not built yet")
