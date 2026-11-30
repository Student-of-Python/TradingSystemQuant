'''
src/strategy/indicators/base.py
'''
from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal


class OutOfOrderBarError(ValueError):
    '''Raised when a timestamp is not strictly after the last accepted one.'''


class Indicator[T](ABC):

    def __init__(self, min_periods: int) -> None:
        if min_periods < 1:
            raise ValueError("min_periods must be >= 1")
        self._min_periods = min_periods
        self._count = 0
        self._last_timestamp: datetime | None = None
        self._value: T | None = None

    @property
    def min_periods(self) -> int:
        return self._min_periods

    @property
    def is_ready(self) -> bool:
        '''True once enough data has been seen to produce a value.'''
        return self._count >= self._min_periods

    @property
    def value(self) -> T | None:
        '''Latest snapshot, or None if not ready.'''
        return self._value

    @property
    def last_timestamp(self) -> datetime | None:
        return self._last_timestamp

    def update(self, timestamp: datetime, value: Decimal) -> T | None:
        '''Feeds one observation. Returns the new snapshot, or None if not ready.

        Raises ValueError for a naive timestamp and OutOfOrderBarError if the
        timestamp is not strictly newer than the last accepted one.
        '''
        if timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware (UTC)")
        if self._last_timestamp is not None and timestamp <= self._last_timestamp:
            raise OutOfOrderBarError(
                f"timestamp {timestamp.isoformat()} is not after "
                f"last timestamp {self._last_timestamp.isoformat()}"
            )

        self._observe(value)
        self._last_timestamp = timestamp
        self._count += 1

        self._value = self._compute() if self.is_ready else None
        return self._value

    @abstractmethod
    def _observe(self, value: Decimal) -> None:
        '''Stores whatever the indicator needs from the observed value.'''

    @abstractmethod
    def _compute(self) -> T:
        '''Computes the snapshot. Only called once the indicator is ready.'''
