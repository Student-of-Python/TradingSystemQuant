'''
src/strategy/sma_crossover.py
'''
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.value import Signal
from src.strategy.indicators.sma import SimpleMovingAverage


class SmaCrossOverStrategy:
    '''Simple SMA crossover strategy.
    '''

    def __init__(
        self,
        symbol: str,
        short_window: int = 20,
        long_window: int = 50,
        units: Decimal = Decimal("1"),
    ):
        self._symbol = symbol
        self._short = short_window
        self._long = long_window
        self._units = units
        self._fast_sma = SimpleMovingAverage(short_window)
        self._slow_sma = SimpleMovingAverage(long_window)
        self._prev_fast: Decimal | None = None
        self._prev_slow: Decimal | None = None

    @property
    def strategy_id(self) -> str:
        return f"sma_crossover_{self._short}_{self._long}"

    @property
    def symbol(self) -> str:
        return self._symbol

    def on_warmup(
        self,
        historical_bars: Sequence[MarketBar],
        timestamps: Sequence[datetime],
    ) -> None:
        if len(historical_bars) != len(timestamps):
            raise ValueError("historical_bars and timestamps must have the same length")
        for bar, ts in zip(historical_bars, timestamps):
            if bar.symbol != self._symbol:
                continue
            self._fast_sma.update(ts, bar.close)
            self._slow_sma.update(ts, bar.close)
        if self._fast_sma.is_ready and self._slow_sma.is_ready:
            self._prev_fast = self._fast_sma.value
            self._prev_slow = self._slow_sma.value

    def on_bar(self, bar: MarketBar, timestamp: datetime) -> Signal | None:
        if bar.symbol != self._symbol:
            return None

        self._fast_sma.update(timestamp, bar.close)
        self._slow_sma.update(timestamp, bar.close)

        if not (self._fast_sma.is_ready and self._slow_sma.is_ready):
            return None

        fast = self._fast_sma.value
        slow = self._slow_sma.value
        assert fast is not None and slow is not None

        action = None
        if self._prev_fast is not None and self._prev_slow is not None:
            if self._prev_fast <= self._prev_slow and fast > slow:
                action = StrategyAction.BUY
            elif self._prev_fast >= self._prev_slow and fast < slow:
                action = StrategyAction.SELL

        self._prev_fast = fast
        self._prev_slow = slow

        if action is None:
            return None

        return Signal(
            symbol=self._symbol,
            action=action,
            units=self._units,
            confidence=Decimal("1"),
            strategy_name=self.strategy_id,
            price=bar.close,
        )
