'''Alpaca historical option bars, cached by OCC symbol.'''
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd


class OptionBarCache:
    def __init__(self, api_key: str, secret_key: str, cache_dir: Path) -> None:
        from alpaca.data.historical.option import OptionHistoricalDataClient

        self._client = OptionHistoricalDataClient(api_key, secret_key)
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._series: dict[str, pd.Series] = {}

    def ensure(self, symbol: str, start: date, end: date) -> None:
        if symbol in self._series:
            return
        path = self._cache_dir / f"{symbol}.csv"
        if path.exists():
            frame = pd.read_csv(path, parse_dates=["date"])
            if not frame.empty:
                self._series[symbol] = frame.set_index("date")["close"].sort_index()
                return
        from alpaca.data.requests import OptionBarsRequest
        from alpaca.data.timeframe import TimeFrame

        start_dt = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
        end_dt = datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=1)
        try:
            bars = self._client.get_option_bars(
                OptionBarsRequest(
                    symbol_or_symbols=symbol,
                    timeframe=TimeFrame.Day,
                    start=start_dt,
                    end=end_dt,
                )
            )
            raw = bars.data.get(symbol, [])
        except Exception:
            raw = []
        rows = []
        for bar in raw:
            ts = pd.Timestamp(bar.timestamp)
            if ts.tzinfo is not None:
                ts = ts.tz_convert("UTC")
            rows.append({"date": ts.tz_localize(None).normalize(), "close": float(bar.close)})
        frame = pd.DataFrame(rows)
        if frame.empty:
            self._series[symbol] = pd.Series(dtype=float)
            return
        frame = frame.drop_duplicates("date").sort_values("date")
        frame.to_csv(path, index=False)
        self._series[symbol] = frame.set_index("date")["close"]

    def price(self, symbol: str, day: date, *, max_stale_days: int = 4) -> float | None:
        series = self._series.get(symbol)
        if series is None or series.empty:
            return None
        stamp = pd.Timestamp(day)
        prior = series.loc[:stamp]
        if prior.empty:
            return None
        last_day = pd.Timestamp(prior.index[-1]).date()
        if (day - last_day).days > max_stale_days:
            return None
        return float(prior.iloc[-1])
