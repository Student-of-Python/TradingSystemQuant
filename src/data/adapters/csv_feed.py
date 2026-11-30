'''
src/data/adapters/csv_feed.py

Reads bars from a CSV file. For backtests and tests -- no network, no API keys.

Expected header (vwap / trade_count optional, may be blank):
symbol,timestamp,resolution,open,high,low,close,volume,vwap,trade_count
AAPL,2026-11-03T14:30:00+00:00,DAILY,100,105,99,104,1000,,
'''
import csv
from datetime import datetime
from pathlib import Path
from typing import Sequence

from src.core.results import Error, ErrorCode, Result
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar

COLUMNS = ("symbol", "timestamp", "resolution", "open", "high", "low", "close", "volume", "vwap", "trade_count")


class CsvDataFeed:
    '''
    CSV market feed. A bad row fails the whole load (with the line number) instead of being skipped,
    so a backtest never silently runs on data with holes in it.
    '''

    def __init__(self, path: str | Path):
        self._path = Path(path)

    def _load(self) -> list[MarketBar]:
        '''Raises OSError if the file can't be read, ValueError (with line number) on a bad row'''
        bars = []
        with self._path.open(newline="") as f:
            # line 1 is the header, so data starts at line 2
            for line_no, row in enumerate(csv.DictReader(f), start=2):
                row = {k: (v if v != "" else None) for k, v in row.items()}
                try:
                    bars.append(MarketBar.from_dict(row))
                except ValueError as e:
                    raise ValueError(f"{self._path.name} line {line_no}: {e}") from None
        return bars

    def get_historical_bars(self,
                            symbol: str,
                            start: datetime,
                            end: datetime,
                            timeframe: TimeResolution = TimeResolution.DAILY) -> Result[tuple[MarketBar, ...]]:
        '''Bars for symbol/timeframe with start <= timestamp <= end, oldest first'''
        try:
            all_bars = self._load()
        except OSError as e:
            return Result.failure(Error.connection_failed(f"could not read {self._path}: {e}", {"path": str(self._path)}))
        except ValueError as e:
            return Result.failure(Error(code=ErrorCode.INVALID_DATA, msg=str(e), details={"path": str(self._path)}))

        bars = [
            b for b in all_bars
            if b.symbol == symbol and b.resolution == timeframe and start <= b.timestamp <= end
        ]
        return Result.successful(tuple(sorted(bars, key=lambda b: b.timestamp)))

    def start_stream(self, symbols: Sequence[str]) -> None:
        raise NotImplementedError("CSV feed is historical only")

    def stop_stream(self) -> None:
        raise NotImplementedError("CSV feed is historical only")

    def drain_live(self) -> list[MarketBar]:
        return []


def write_bars_csv(path: str | Path, bars: Sequence[MarketBar]) -> None:
    '''Writes bars in the format CsvDataFeed reads. Decimals are written as exact strings.'''
    with Path(path).open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for b in bars:
            writer.writerow([
                b.symbol, b.timestamp.isoformat(), b.resolution.value,
                b.open, b.high, b.low, b.close, b.volume,
                "" if b.vwap is None else b.vwap,
                "" if b.trade_count is None else b.trade_count,
            ])
