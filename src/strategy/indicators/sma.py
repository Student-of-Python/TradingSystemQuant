'''
src/strategy/indicators/sma.py
'''
from collections import deque
from decimal import Decimal

from src.strategy.indicators.base import Indicator


class SimpleMovingAverage(Indicator[Decimal]):
    '''Arithmetic mean of the last `period` values.'''

    def __init__(self, period: int) -> None:
        super().__init__(min_periods=period)
        self._period = period
        self._values: deque[Decimal] = deque(maxlen=period)

    @property
    def period(self) -> int:
        return self._period

    def _observe(self, value: Decimal) -> None:
        self._values.append(value)

    def _compute(self) -> Decimal:
        return sum(self._values, Decimal("0")) / Decimal(self._period)
