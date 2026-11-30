'''
src/strategy/base.py
'''
from datetime import datetime
from typing import Protocol, Sequence

from src.data.domain.value import MarketBar
from src.strategy.domain.value import Signal


class Strategy(Protocol):
    '''
    Protocol for strategies.

    Strategies never see the Router or Events — only MarketBar values.
    '''

    @property
    def strategy_id(self) -> str:
        ...

    @property
    def symbol(self) -> str:
        '''Ticker this strategy trades.'''
        ...

    def on_warmup(
        self,
        historical_bars: Sequence[MarketBar],
        timestamps: Sequence[datetime],
    ) -> None:
        # Sequence of bars, not DataFrame/events. This helps keep the strategy library free.
        # timestamps[i] is the UTC time of historical_bars[i].
        '''Warms strategy up with historical data'''
        ...

    def on_bar(self, bar: MarketBar, timestamp: datetime) -> Signal | None:
        '''Strategy intent based on a new market bar, or None if no trade.'''
        ...
