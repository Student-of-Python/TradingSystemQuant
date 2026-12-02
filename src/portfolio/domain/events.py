'''
src/portfolio/domain/events.py
'''
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.core.base_event import BaseEvent
from src.core.results.exceptions import InitializationInvalidDataValue
from src.portfolio.domain.value import (
    DriftDiscrepancy,
    FillSide,
    check_finite_decimal,
    check_non_blank_str,
    check_utc_datetime,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioUpdatedEvent(BaseEvent):
    """Published when a booked fill updates a virtual strategy ledger."""

    fill_id: str
    symbol: str
    side: FillSide
    quantity: Decimal
    price: Decimal
    strategy_name: str
    strategy_cash: Decimal
    strategy_quantity: Decimal
    net_quantity: Decimal

    def __post_init__(self) -> None:
        check_non_blank_str(self.fill_id, "fill_id")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        if not isinstance(self.side, FillSide):
            raise InitializationInvalidDataValue(f"side must be FillSide, got {self.side!r}")
        check_finite_decimal(self.quantity, "quantity", strictly_positive=True)
        check_finite_decimal(self.price, "price", strictly_positive=True)
        check_finite_decimal(self.strategy_cash, "strategy_cash", allow_negative=True)
        check_finite_decimal(self.strategy_quantity, "strategy_quantity", allow_negative=True)
        check_finite_decimal(self.net_quantity, "net_quantity", allow_negative=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationPassedEvent(BaseEvent):
    """Published when virtual portfolio positions and cash reconcile cleanly with the broker."""

    checked_at: datetime
    broker_cash: Decimal
    ledger_cash: Decimal
    cash_delta: Decimal
    symbols_checked: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "checked_at", check_utc_datetime(self.checked_at, "checked_at"))
        check_finite_decimal(self.broker_cash, "broker_cash", allow_negative=True)
        check_finite_decimal(self.ledger_cash, "ledger_cash", allow_negative=True)
        check_finite_decimal(self.cash_delta, "cash_delta", allow_negative=True)
        if isinstance(self.symbols_checked, bool) or not isinstance(self.symbols_checked, int) or self.symbols_checked < 0:
            raise InitializationInvalidDataValue("symbols_checked must be a non-negative integer.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationDriftEvent(BaseEvent):
    """Published immediately when physical broker balances diverge from virtual ledgers."""

    checked_at: datetime
    broker_cash: Decimal
    ledger_cash: Decimal
    cash_delta: Decimal
    cash_tolerance: Decimal
    discrepancies: tuple[DriftDiscrepancy, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "checked_at", check_utc_datetime(self.checked_at, "checked_at"))
        check_finite_decimal(self.broker_cash, "broker_cash", allow_negative=True)
        check_finite_decimal(self.ledger_cash, "ledger_cash", allow_negative=True)
        check_finite_decimal(self.cash_delta, "cash_delta", allow_negative=True)
        check_finite_decimal(self.cash_tolerance, "cash_tolerance")
        if not isinstance(self.discrepancies, tuple) or not all(
            isinstance(item, DriftDiscrepancy) for item in self.discrepancies
        ):
            raise InitializationInvalidDataValue("discrepancies must be a tuple of DriftDiscrepancy.")
        if not self.discrepancies and abs(self.cash_delta) <= self.cash_tolerance:
            raise InitializationInvalidDataValue(
                "ReconciliationDriftEvent requires at least one position discrepancy or cash drift beyond tolerance."
            )
