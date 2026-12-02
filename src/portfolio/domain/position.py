'''
src/portfolio/domain/position.py
'''
from decimal import Decimal

from src.core.results.exceptions import InitializationInvalidDataValue
from src.portfolio.domain.value import FillNotice, FillSide, PositionSnapshot

_ZERO = Decimal("0")


class Position:
    '''Tracks signed share exposure, cost basis, realized PnL, and mark-to-market value.'''

    __slots__ = (
        "_symbol",
        "_quantity",
        "_cost_basis",
        "_last_price",
        "_realized_pnl",
        "_commissions_paid",
    )

    def __init__(self, symbol: str) -> None:
        if not isinstance(symbol, str) or not symbol.strip():
            raise InitializationInvalidDataValue("symbol must be a non-empty string.")
        self._symbol = symbol
        self._quantity = _ZERO
        self._cost_basis = _ZERO
        self._last_price = _ZERO
        self._realized_pnl = _ZERO
        self._commissions_paid = _ZERO

    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def quantity(self) -> Decimal:
        return self._quantity

    @property
    def avg_entry_price(self) -> Decimal:
        if self._quantity == _ZERO:
            return _ZERO
        return abs(self._cost_basis) / abs(self._quantity)

    @property
    def last_price(self) -> Decimal:
        return self._last_price

    @property
    def market_value(self) -> Decimal:
        return self._quantity * self._last_price

    @property
    def realized_pnl(self) -> Decimal:
        return self._realized_pnl

    @property
    def unrealized_pnl(self) -> Decimal:
        if self._quantity == _ZERO:
            return _ZERO
        return self.market_value - self._cost_basis

    @property
    def commissions_paid(self) -> Decimal:
        return self._commissions_paid

    def mark_to_market(self, price: Decimal) -> None:
        if not isinstance(price, Decimal) or not price.is_finite() or price <= _ZERO:
            raise InitializationInvalidDataValue(f"Market price must be > 0, got {price!r}")
        self._last_price = price

    def apply_fill(self, fill: FillNotice) -> Decimal:
        '''Applies fill math and returns the net cash change for the strategy ledger.'''
        if fill.symbol != self._symbol:
            raise ValueError(f"Fill symbol {fill.symbol!r} does not match position {self._symbol!r}.")

        signed_fill = fill.quantity if fill.side == FillSide.BUY else -fill.quantity
        cash_delta = -(signed_fill * fill.price) - fill.commission

        if self._quantity == _ZERO:
            self._quantity = signed_fill
            self._cost_basis = signed_fill * fill.price
            self._realized_pnl -= fill.commission
        elif (self._quantity > _ZERO and signed_fill > _ZERO) or (
            self._quantity < _ZERO and signed_fill < _ZERO
        ):
            self._quantity += signed_fill
            self._cost_basis += signed_fill * fill.price
            self._realized_pnl -= fill.commission
        else:
            old_abs = abs(self._quantity)
            closed_qty = min(old_abs, fill.quantity)
            direction = Decimal("1") if self._quantity > _ZERO else Decimal("-1")

            if closed_qty == old_abs:
                closed_cost = self._cost_basis
            else:
                closed_cost = (self._cost_basis * closed_qty) / old_abs

            trade_pnl = (direction * closed_qty * fill.price) - closed_cost
            self._realized_pnl += trade_pnl - fill.commission

            new_qty = self._quantity + signed_fill
            self._quantity = new_qty
            if new_qty == _ZERO:
                self._cost_basis = _ZERO
            elif closed_qty < old_abs:
                self._cost_basis -= closed_cost
            else:
                self._cost_basis = new_qty * fill.price

        self._last_price = fill.price
        self._commissions_paid += fill.commission
        return cash_delta

    def snapshot(self) -> PositionSnapshot:
        return PositionSnapshot(
            symbol=self._symbol,
            quantity=self._quantity,
            avg_entry_price=self.avg_entry_price,
            market_price=self._last_price,
            realized_pnl=self._realized_pnl,
            unrealized_pnl=self.unrealized_pnl,
            market_value=self.market_value,
            commissions_paid=self._commissions_paid,
        )
