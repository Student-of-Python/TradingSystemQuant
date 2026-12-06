'''
Bridge for https://github.com/nealp/MARL_strategy

Uses the published agent weight CSVs + the same discrete meta-agent allocator
from analysis/backtest.py to decide when to buy/sell a focus ticker inside
TradingSystemQuant. Does not require torch/stable-baselines3 at inference time.
'''
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.value import StrategyOutput
from src.strategy.sizing import units_for_budget

REPO_ROOT = Path(__file__).resolve().parents[3]
MARL_ROOT = REPO_ROOT / "external" / "MARL_strategy"
RESULTS = MARL_ROOT / "results"

# Mirror external/MARL_strategy/analysis/backtest.py
META_LOOKBACK = 30
META_REBALANCE_DAYS = 20
META_DD_PENALTY = 3.0
META_LO_THRESH = 0.15
META_HI_THRESH = 0.40
META_W_LO = 0.60
META_W_HI = 0.75


def _composite_signal(returns: pd.Series) -> float:
    import numpy as np
    r = returns.to_numpy(dtype=float)
    return float(r.mean() / (r.std() + 1e-8) * (252 ** 0.5))


def _discrete_allocation(diff: float) -> tuple[float, float]:
    if abs(diff) < META_LO_THRESH:
        return 0.5, 0.5
    if abs(diff) < META_HI_THRESH:
        w1 = META_W_LO if diff > 0 else (1.0 - META_W_LO)
    else:
        w1 = META_W_HI if diff > 0 else (1.0 - META_W_HI)
    return w1, 1.0 - w1


def load_marl_blended_weights(symbol: str) -> pd.Series:
    '''
    Blend agent1/agent2 target weights for `symbol` with the meta-agent
    allocation schedule derived from agent returns.
    '''
    w1 = pd.read_csv(RESULTS / "agent1_test_weights.csv", parse_dates=["date"]).set_index("date")
    w2 = pd.read_csv(RESULTS / "agent2_test_weights.csv", parse_dates=["date"]).set_index("date")
    r1 = pd.read_csv(RESULTS / "agent1_test_returns.csv", parse_dates=["date"]).set_index("date")["log_return"]
    r2 = pd.read_csv(RESULTS / "agent2_test_returns.csv", parse_dates=["date"]).set_index("date")["log_return"]

    if symbol not in w1.columns or symbol not in w2.columns:
        raise KeyError(f"{symbol} not in MARL agent weight universes")

    shared = w1.index.intersection(w2.index).intersection(r1.index).intersection(r2.index)
    w1 = w1.loc[shared]
    w2 = w2.loc[shared]
    r1 = r1.loc[shared]
    r2 = r2.loc[shared]

    blended = []
    alloc_w1, alloc_w2 = 0.5, 0.5
    val1 = 1.0
    val2 = 1.0
    peak1 = 1.0
    peak2 = 1.0
    history1: list[float] = []
    history2: list[float] = []

    for i, date in enumerate(shared):
        history1.append(float(r1.iloc[i]))
        history2.append(float(r2.iloc[i]))
        val1 *= math.exp(float(r1.iloc[i]))
        val2 *= math.exp(float(r2.iloc[i]))
        peak1 = max(peak1, val1)
        peak2 = max(peak2, val2)

        if i >= META_LOOKBACK and i % META_REBALANCE_DAYS == 0:
            s1 = _composite_signal(pd.Series(history1[-META_LOOKBACK:]))
            s2 = _composite_signal(pd.Series(history2[-META_LOOKBACK:]))
            dd1 = val1 / peak1 - 1.0
            dd2 = val2 / peak2 - 1.0
            s1 += META_DD_PENALTY * dd1
            s2 += META_DD_PENALTY * dd2
            alloc_w1, alloc_w2 = _discrete_allocation(s1 - s2)

        target = alloc_w1 * float(w1.loc[date, symbol]) + alloc_w2 * float(w2.loc[date, symbol])
        blended.append((date, target))

    series = pd.Series({d: t for d, t in blended}).sort_index()
    idx = pd.DatetimeIndex(series.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    else:
        idx = idx.tz_convert("UTC")
    series.index = idx.normalize()
    return series


class MarlMetaStrategy:
    '''
    Strategy protocol adapter for the MARL meta-agent portfolio.

    Emits BUY when the blended target weight for `symbol` rises across
    `entry_weight`, SELL when it falls across `exit_weight`.
    '''

    def __init__(
        self,
        symbol: str = "AAPL",
        *,
        units: Decimal = Decimal("50"),
        entry_weight: float = 0.04,
        exit_weight: float = 0.02,
        weights: pd.Series | None = None,
        budget: Decimal | None = None,
    ) -> None:
        self._symbol = symbol
        self._units = units
        self._budget = budget
        self._entry = entry_weight
        self._exit = exit_weight
        self._weights = weights if weights is not None else load_marl_blended_weights(symbol)
        self._in_position = False
        self._last_weight: float | None = None

    @property
    def strategy_id(self) -> str:
        return f"marl_meta_{self._symbol.lower()}"

    @property
    def symbol(self) -> str:
        return self._symbol

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        for bar in historical_bars:
            if bar.symbol == self._symbol:
                self._last_weight = self._weight_on(bar.timestamp)

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        if bar.symbol != self._symbol:
            return None
        weight = self._weight_on(bar.timestamp)
        if weight is None:
            return None
        self._last_weight = weight

        action = None
        if not self._in_position and weight >= self._entry:
            action = StrategyAction.BUY
            self._in_position = True
        elif self._in_position and weight <= self._exit:
            action = StrategyAction.SELL
            self._in_position = False

        if action is None:
            return None

        confidence = min(Decimal("1"), Decimal(str(round(abs(weight) * 10, 4))))
        # Scale the cash budget by conviction (weight vs entry threshold).
        budget = self._budget
        if budget is not None and self._entry > 0:
            scale = min(Decimal("1"), Decimal(str(weight)) / Decimal(str(self._entry)))
            budget = (budget * scale).quantize(Decimal("0.01"))
        return StrategyOutput(
            symbol=self._symbol,
            action=action,
            units=units_for_budget(budget, self._units, bar.close),
            confidence=confidence,
            strategy_name=self.strategy_id,
            price=bar.close,
        )

    def _weight_on(self, ts: datetime) -> float | None:
        if self._weights.empty:
            return None
        # Match by calendar date (weights are daily).
        day = pd.Timestamp(ts).tz_convert("UTC").normalize()
        if day in self._weights.index:
            return float(self._weights.loc[day])
        # Nearest prior weight on/before this day.
        prior = self._weights.loc[:day]
        if prior.empty:
            return None
        return float(prior.iloc[-1])
