'''
src/portfolio/protocol.py
'''
from decimal import Decimal
from typing import Protocol

from src.portfolio.domain.value import (
    BrokerAccountSnapshot,
    PortfolioSnapshot,
    StrategyAccountSnapshot,
)


class PortfolioReader(Protocol):
    '''Read-only portfolio interface for risk checks and strategy sizing.'''

    @property
    def total_cash(self) -> Decimal:
        ...

    @property
    def total_equity(self) -> Decimal:
        ...

    def strategy_cash(self, strategy_name: str) -> Decimal:
        ...

    def strategy_buying_power(self, strategy_name: str) -> Decimal:
        ...

    def strategy_equity(self, strategy_name: str) -> Decimal:
        ...

    def strategy_quantity(self, strategy_name: str, symbol: str) -> Decimal:
        ...

    def net_quantity(self, symbol: str) -> Decimal:
        ...

    def strategy_snapshot(self, strategy_name: str) -> StrategyAccountSnapshot:
        ...

    def snapshot(self) -> PortfolioSnapshot:
        ...


class BrokerAccountPort(Protocol):
    '''Read-only port returning the physical broker account and net positions.'''

    def get_account_snapshot(self) -> BrokerAccountSnapshot:
        ...
