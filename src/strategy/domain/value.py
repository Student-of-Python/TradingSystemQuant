'''
src/strategy/domain/value.py
'''
from dataclasses import dataclass
from decimal import Decimal

from src.strategy.domain.enums import StrategyAction


@dataclass(frozen=True)
class Signal:
    '''Trading intent produced by a strategy.'''

    symbol: str
    action: StrategyAction
    units: Decimal
    confidence: Decimal
    strategy_name: str
    price: Decimal
