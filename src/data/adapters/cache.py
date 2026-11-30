'''
src/data/adapters/cache.py

Disk cache that wraps any provider:  CachedDataFeed(AlpacaDataFeed(...), "data_cache/")
First request downloads and saves a CSV; the same request later reads the file instead of hitting the API.
Cache files use the CsvDataFeed format, so they double as backtest data.
'''
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Sequence

from src.core.results import Result
from src.data.adapters.csv_feed import CsvDataFeed, write_bars_csv
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.data.feed import MarketDataProvider


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CachedDataFeed:
    '''
    Not cached on purpose:
    - failures (so a network blip doesn't get saved as "no data")
    - requests whose end is in the future (those bars don't exist yet; caching would freeze an incomplete answer)

    If the provider has a `cache_tag` (Alpaca: feed + price adjustment), it goes in the filename, so
    split-adjusted and raw prices never share a file.
    max_age: refetch files older than this. Split-adjusted history changes after every split,
    so adjusted data shouldn't be trusted forever. None = files never expire.
    '''

    def __init__(self,
                 provider: MarketDataProvider,
                 cache_dir: str | Path,
                 clock: Callable[[], datetime] = _utc_now,
                 max_age: timedelta | None = None):
        self._provider = provider
        self._dir = Path(cache_dir)
        self._clock = clock
        self._max_age = max_age
        self._tag = re.sub(r"[^A-Za-z0-9]+", "-", getattr(provider, "cache_tag", ""))

    def _fresh(self, path: Path) -> bool:
        if not path.exists():
            return False
        if self._max_age is None:
            return True
        saved_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        return self._clock() - saved_at <= self._max_age

    def _path(self, symbol: str, start: datetime, end: datetime, timeframe: TimeResolution) -> Path:
        fmt = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_symbol = re.sub(r"[^A-Za-z0-9]+", "-", symbol)   # e.g. BTC/USD -> BTC-USD
        tag = f"_{self._tag}" if self._tag else ""
        return self._dir / f"{safe_symbol}_{timeframe.value}{tag}_{fmt(start)}_{fmt(end)}.csv"

    def get_historical_bars(self,
                            symbol: str,
                            start: datetime,
                            end: datetime,
                            timeframe: TimeResolution = TimeResolution.DAILY) -> Result[tuple[MarketBar, ...]]:
        path = self._path(symbol, start, end, timeframe)
        if self._fresh(path):
            return CsvDataFeed(path).get_historical_bars(symbol, start, end, timeframe)

        result = self._provider.get_historical_bars(symbol, start, end, timeframe)
        if result.is_success and end <= self._clock():
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            write_bars_csv(tmp, result.value)
            os.replace(tmp, path)   # atomic: a crash mid-write never leaves a half-written cache file
        return result

    def start_stream(self, symbols: Sequence[str]) -> None:
        self._provider.start_stream(symbols)

    def stop_stream(self) -> None:
        self._provider.stop_stream()

    def drain_live(self) -> list[MarketBar]:
        return self._provider.drain_live()   # live bars aren't cached
