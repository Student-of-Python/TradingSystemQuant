'''
src/strategy/domain/enums.py
'''
from enum import StrEnum


class StrategyAction(StrEnum):
    '''Actions a strategy can take for MVP.'''

    BUY = 'BUY'
    SELL = 'SELL'
