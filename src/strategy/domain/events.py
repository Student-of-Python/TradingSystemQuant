'''
src/strategy/domain/events.py
'''
from dataclasses import dataclass

from src.core import BaseEvent
from src.strategy.domain.value import Signal


@dataclass(frozen=True)
class SignalEvent(BaseEvent):
    '''Bus event wrapping a strategy Signal for Risk to evaluate.'''

    signal: Signal


'''
Let's hold off on these for now -- Gleb
@dataclass(frozen=True)
class Metric:
    name: str
    value: float



@dataclass(frozen=True)
class MetricEvent(Event):
    symbol: str
    strategy_name: str
    metrics: list[Metric]

'''
