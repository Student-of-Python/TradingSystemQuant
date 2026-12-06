'''
src/replay.py

Walk MarketBars through TradingPipeline + FakeBroker.
Each fill uses that bar's close and UTC timestamp. No Alpaca calls here.
'''
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.execution.adapters.fake_broker import FakeBroker
from src.execution.domain.events import FillEvent
from src.pipeline import TradingPipeline
from src.portfolio.domain.ledger import Portfolio
from src.risk.domain.rules import KillSwitchRule, MaxOrderValueRule, MaxUnitSizeRule
from src.strategy.base import Strategy
from src.strategy.sma_crossover import SmaCrossOverStrategy


class ControllableClock:
    '''A clock the replay can move to each bar's timestamp.'''

    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime(1970, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


class _NullFeed:
    '''Satisfies MarketDataProvider when bars are supplied by the caller.'''

    def get_historical_bars(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
    ) -> Sequence[MarketBar]:
        return ()

    def start_stream(self, symbols: Sequence[str]) -> None:
        return None

    def stop_stream(self) -> None:
        return None


class FakeReplaySession:
    '''
    One FakeBroker + TradingPipeline shared by the seed and the live loop.
    process_bar runs one bar end-to-end and returns a JSONL row.
    '''

    def __init__(
        self,
        strategy: Strategy,
        *,
        starting_cash: Decimal = Decimal("100000"),
        max_units: Decimal = Decimal("5000"),
        max_order_value: Decimal = Decimal("100000"),
    ) -> None:
        self.strategy = strategy
        self.clock = ControllableClock()
        self.broker = FakeBroker(
            initial_cash=starting_cash,
            fill_mode="immediate",
            clock=self.clock,
        )
        self.portfolio = Portfolio({strategy.strategy_id: starting_cash})
        self.pipeline = TradingPipeline(
            data_provider=_NullFeed(),
            strategies=(strategy,),
            risk_rules=(
                KillSwitchRule(engaged=False),
                MaxUnitSizeRule(max_units),
                MaxOrderValueRule(max_order_value),
            ),
            broker=self.broker,
            portfolio=self.portfolio,
        )
        self._fills_this_bar: list[FillEvent] = []

        def on_fill(event: FillEvent) -> None:
            self._fills_this_bar.append(event)

        self.pipeline.router.subscribe(FillEvent, on_fill)
        self.pipeline.start()

    def process_bar(self, bar: MarketBar) -> dict[str, Any]:
        self._fills_this_bar.clear()
        self.clock.now = bar.timestamp
        self.broker.set_price(bar.symbol, bar.close)
        self.pipeline.process_bar(bar)

        fill_payload = None
        if self._fills_this_bar:
            fill = self._fills_this_bar[0]
            fill_payload = {
                "side": fill.side.value,
                "quantity": str(fill.fill.quantity),
                "price": str(fill.fill.price),
                "timestamp": fill.fill.timestamp.isoformat(),
                "strategy": fill.strategy_name,
            }

        return {
            "time": bar.timestamp.isoformat(),
            "symbol": bar.symbol,
            "open": str(bar.open),
            "high": str(bar.high),
            "low": str(bar.low),
            "close": str(bar.close),
            "volume": str(bar.volume),
            "strategy": self.strategy.strategy_id,
            "fill": fill_payload,
        }

    def stop(self) -> None:
        self.pipeline.stop()


def append_log_rows(path: Path | str, rows: Sequence[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def write_log_rows(path: Path | str, rows: Sequence[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def replay_bars(
    bars: Sequence[MarketBar],
    strategy: Strategy | None = None,
    *,
    symbol: str = "AAPL",
    short_window: int = 5,
    long_window: int = 20,
    units: Decimal = Decimal("1"),
    starting_cash: Decimal = Decimal("100000"),
    log_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    '''
    Replay bars oldest-first through one strategy + risk + FakeBroker.
    Pass `strategy` to use a concrete model; otherwise builds SmaCrossOverStrategy.
    '''
    if strategy is None:
        strategy = SmaCrossOverStrategy(
            symbol,
            short_window=short_window,
            long_window=long_window,
            units=units,
        )

    if not bars:
        rows: list[dict[str, Any]] = []
        if log_path is not None:
            write_log_rows(log_path, rows)
        return rows

    session = FakeReplaySession(strategy, starting_cash=starting_cash)
    try:
        rows = [session.process_bar(bar) for bar in bars]
    finally:
        session.stop()

    if log_path is not None:
        write_log_rows(log_path, rows)

    return rows
