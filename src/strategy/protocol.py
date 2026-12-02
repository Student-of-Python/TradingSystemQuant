'''
src/strategy/protocol.py
'''
from typing import Protocol, Sequence, TypeAlias, TypeVar

from src.data.domain.value import MarketBar

BulkData: TypeAlias = Sequence[MarketBar]
T_co = TypeVar("T_co", covariant=True)


class Indicator(Protocol[T_co]):
    '''Protocol for composable stateful mathematical indicators.'''

    def update(self, data: MarketBar) -> None:
        ...

    def warmup(self, data: BulkData) -> None:
        ...

    @property
    def is_ready(self) -> bool:
        ...

    @property
    def value(self) -> T_co | None:
        ...
