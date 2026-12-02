'''
src/portfolio/domain/value.py
'''
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from src.core.results.exceptions import InitializationInvalidDataValue


class FillSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


def check_non_blank_str(value: object, field_name: str) -> str:
    """Validate that value is a non-empty, non-whitespace string."""
    if not isinstance(value, str) or not value.strip():
        raise InitializationInvalidDataValue(f"{field_name} must be a non-empty string.")
    return value


def check_finite_decimal(
    value: object,
    field_name: str,
    *,
    strictly_positive: bool = False,
    allow_negative: bool = False,
) -> Decimal:
    """Validate that value is a finite Decimal satisfying sign bounds."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InitializationInvalidDataValue(f"{field_name} must be a finite Decimal, got {value!r}")
    if strictly_positive and value <= 0:
        raise InitializationInvalidDataValue(f"{field_name} must be > 0, got {value}")
    if not allow_negative and not strictly_positive and value < 0:
        raise InitializationInvalidDataValue(f"{field_name} must be >= 0, got {value}")
    return value


def check_utc_datetime(value: object, field_name: str) -> datetime:
    """Validate a timezone-aware datetime and normalize it to UTC."""
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InitializationInvalidDataValue(f"{field_name} must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True, kw_only=True)
class FillNotice:
    fill_id: str
    symbol: str
    side: FillSide
    quantity: Decimal
    price: Decimal
    timestamp: datetime
    strategy_name: str
    commission: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        check_non_blank_str(self.fill_id, "fill_id")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        if not isinstance(self.side, FillSide):
            raise InitializationInvalidDataValue(f"side must be a FillSide, got {self.side!r}")
        check_finite_decimal(self.quantity, "quantity", strictly_positive=True)
        check_finite_decimal(self.price, "price", strictly_positive=True)
        check_finite_decimal(self.commission, "commission")
        object.__setattr__(self, "timestamp", check_utc_datetime(self.timestamp, "timestamp"))


@dataclass(frozen=True, slots=True, kw_only=True)
class PositionSnapshot:
    symbol: str
    quantity: Decimal
    avg_entry_price: Decimal
    market_price: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    market_value: Decimal
    commissions_paid: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class NetPositionSnapshot:
    symbol: str
    quantity: Decimal
    market_price: Decimal
    market_value: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    commissions_paid: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class StrategyAccountSnapshot:
    strategy_name: str
    initial_cash: Decimal
    cash: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    commissions_paid: Decimal = Decimal("0")
    positions: Mapping[str, PositionSnapshot]


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioSnapshot:
    initial_cash: Decimal
    unallocated_cash: Decimal
    cash: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    commissions_paid: Decimal = Decimal("0")
    strategies: Mapping[str, StrategyAccountSnapshot]
    net_positions: Mapping[str, NetPositionSnapshot]


@dataclass(frozen=True, slots=True, kw_only=True)
class BrokerPositionSnapshot:
    """Physical broker position for a single ticker."""

    symbol: str
    quantity: Decimal

    def __post_init__(self) -> None:
        check_non_blank_str(self.symbol, "symbol")
        check_finite_decimal(self.quantity, "quantity", allow_negative=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class BrokerAccountSnapshot:
    """Physical broker cash and net position snapshot for reconciliation."""

    cash: Decimal
    positions: Mapping[str, Decimal]
    timestamp: datetime

    def __post_init__(self) -> None:
        check_finite_decimal(self.cash, "cash", allow_negative=True)
        object.__setattr__(self, "timestamp", check_utc_datetime(self.timestamp, "timestamp"))
        if not isinstance(self.positions, Mapping):
            raise InitializationInvalidDataValue(
                f"positions must be a Mapping, got {type(self.positions).__name__}"
            )
        normalized: dict[str, Decimal] = {}
        for symbol, qty in self.positions.items():
            check_non_blank_str(symbol, "symbol")
            normalized[symbol] = check_finite_decimal(qty, f"positions[{symbol!r}]", allow_negative=True)
        object.__setattr__(self, "positions", MappingProxyType(normalized))


@dataclass(frozen=True, slots=True, kw_only=True)
class DriftDiscrepancy:
    """Single-symbol discrepancy between virtual net position and broker position."""

    symbol: str
    virtual_quantity: Decimal
    broker_quantity: Decimal
    delta: Decimal

    def __post_init__(self) -> None:
        check_non_blank_str(self.symbol, "symbol")
        check_finite_decimal(self.virtual_quantity, "virtual_quantity", allow_negative=True)
        check_finite_decimal(self.broker_quantity, "broker_quantity", allow_negative=True)
        check_finite_decimal(self.delta, "delta", allow_negative=True)
        if self.delta != self.broker_quantity - self.virtual_quantity:
            raise InitializationInvalidDataValue(
                f"delta ({self.delta}) must equal broker_quantity - virtual_quantity "
                f"({self.broker_quantity - self.virtual_quantity})."
            )
        if self.delta == Decimal("0"):
            raise InitializationInvalidDataValue("DriftDiscrepancy cannot have zero delta.")
