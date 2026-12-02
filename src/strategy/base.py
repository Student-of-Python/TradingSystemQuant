'''
src/strategy/base.py
'''
from typing import Protocol, Sequence

from src.data.domain.value import MarketBar
from src.strategy.domain.value import StrategyOutput


class Strategy(Protocol):
    '''
    Protocol for pure domain strategies (Zone 3).
    '''

    @property
    def strategy_id(self) -> str:
        ...

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        '''Warms strategy up with historical MarketBar data without emitting signals.'''
        ...

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        '''Evaluates a single MarketBar and returns a trading intent or None.'''
        ...
