'''
src/strategy/mean_reversion.py

Buy when price drops a set percent below its SMA; sell when it returns to
(or above) the mean.
'''
from collections.abc import Sequence
from decimal import Decimal

from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.value import StrategyOutput
from src.strategy.sizing import units_for_budget


class MeanReversionStrategy:
    '''Mean-reversion around a simple moving average.'''

    def __init__(
        self,
        symbol: str,
        period: int = 20,
        entry_pct: Decimal = Decimal("0.01"),
        exit_pct: Decimal = Decimal("0"),
        units: Decimal = Decimal("1"),
        budget: Decimal | None = None,
    ):
        if entry_pct < 0 or exit_pct < 0:
            raise ValueError("entry_pct and exit_pct must be >= 0")
        self._symbol = symbol
        self._period = period
        self._entry_pct = entry_pct
        self._exit_pct = exit_pct
        self._units = units
        self._budget = budget
        self._closes: list[Decimal] = []
        self._in_position = False

    @property
    def strategy_id(self) -> str:
        entry = str(self._entry_pct).replace(".", "p")
        exit_ = str(self._exit_pct).replace(".", "p")
        return f"mean_reversion_{self._period}_{entry}_{exit_}"

    @property
    def symbol(self) -> str:
        return self._symbol

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        for bar in historical_bars:
            if bar.symbol != self._symbol:
                continue
            self._closes.append(bar.close)
            if len(self._closes) > self._period:
                self._closes.pop(0)

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        if bar.symbol != self._symbol:
            return None

        self._closes.append(bar.close)
        if len(self._closes) > self._period:
            self._closes.pop(0)
        if len(self._closes) < self._period:
            return None

        mean = sum(self._closes, Decimal("0")) / Decimal(self._period)
        buy_line = mean * (Decimal("1") - self._entry_pct)
        sell_line = mean * (Decimal("1") + self._exit_pct)

        action = None
        if not self._in_position and bar.close <= buy_line:
            action = StrategyAction.BUY
            self._in_position = True
        elif self._in_position and bar.close >= sell_line:
            action = StrategyAction.SELL
            self._in_position = False

        if action is None:
            return None

        return StrategyOutput(
            symbol=self._symbol,
            action=action,
            units=units_for_budget(self._budget, self._units, bar.close),
            confidence=Decimal("1"),
            strategy_name=self.strategy_id,
            price=bar.close,
        )
