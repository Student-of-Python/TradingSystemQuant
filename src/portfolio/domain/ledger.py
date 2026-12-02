'''
src/portfolio/domain/ledger.py
'''
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType

from src.portfolio.domain.position import Position
from src.portfolio.domain.value import (
    FillNotice,
    NetPositionSnapshot,
    PortfolioSnapshot,
    PositionSnapshot,
    StrategyAccountSnapshot,
    check_finite_decimal,
    check_non_blank_str,
)

_ZERO = Decimal("0")


class StrategyAccount:
    '''Tracks cash allowance, virtual positions, and PnL for one strategy.'''

    __slots__ = ("_strategy_name", "_initial_cash", "_cash", "_positions")

    def __init__(self, strategy_name: str, initial_cash: Decimal) -> None:
        check_non_blank_str(strategy_name, "strategy_name")
        check_finite_decimal(initial_cash, "initial_cash")
        self._strategy_name = strategy_name
        self._initial_cash = initial_cash
        self._cash = initial_cash
        self._positions: dict[str, Position] = {}

    @property
    def strategy_name(self) -> str:
        return self._strategy_name

    @property
    def initial_cash(self) -> Decimal:
        return self._initial_cash

    @property
    def cash(self) -> Decimal:
        return self._cash

    @property
    def buying_power(self) -> Decimal:
        return max(_ZERO, self._cash)

    @property
    def realized_pnl(self) -> Decimal:
        return sum((pos.realized_pnl for pos in self._positions.values()), _ZERO)

    @property
    def unrealized_pnl(self) -> Decimal:
        return sum((pos.unrealized_pnl for pos in self._positions.values()), _ZERO)

    @property
    def commissions_paid(self) -> Decimal:
        return sum((pos.commissions_paid for pos in self._positions.values()), _ZERO)

    @property
    def market_value(self) -> Decimal:
        return sum((pos.market_value for pos in self._positions.values()), _ZERO)

    @property
    def equity(self) -> Decimal:
        return self._cash + self.market_value

    def credit_budget(self, amount: Decimal) -> None:
        check_finite_decimal(amount, "amount")
        self._initial_cash += amount
        self._cash += amount

    def apply_fill(self, fill: FillNotice) -> None:
        pos = self._positions.get(fill.symbol)
        if pos is None:
            pos = Position(fill.symbol)
            self._positions[fill.symbol] = pos
        cash_delta = pos.apply_fill(fill)
        self._cash += cash_delta

    def mark_to_market(self, symbol: str, price: Decimal) -> None:
        pos = self._positions.get(symbol)
        if pos is not None:
            pos.mark_to_market(price)

    def quantity_for(self, symbol: str) -> Decimal:
        pos = self._positions.get(symbol)
        return pos.quantity if pos is not None else _ZERO

    def position_for(self, symbol: str) -> PositionSnapshot | None:
        pos = self._positions.get(symbol)
        return pos.snapshot() if pos is not None else None

    def snapshot(self) -> StrategyAccountSnapshot:
        positions = MappingProxyType(
            {symbol: pos.snapshot() for symbol, pos in self._positions.items()}
        )
        return StrategyAccountSnapshot(
            strategy_name=self._strategy_name,
            initial_cash=self._initial_cash,
            cash=self._cash,
            equity=self.equity,
            realized_pnl=self.realized_pnl,
            unrealized_pnl=self.unrealized_pnl,
            commissions_paid=self.commissions_paid,
            positions=positions,
        )


class Portfolio:
    '''Multi-strategy virtual portfolio ledger with global net position aggregation.'''

    def __init__(
        self,
        strategy_budgets: Mapping[str, Decimal] | None = None,
        *,
        unallocated_cash: Decimal = _ZERO,
        allow_unknown_strategies: bool = True,
    ) -> None:
        check_finite_decimal(unallocated_cash, "unallocated_cash")
        self._unallocated_cash = unallocated_cash
        self._allow_unknown_strategies = allow_unknown_strategies
        self._accounts: dict[str, StrategyAccount] = {}
        self._seen_fill_ids: set[str] = set()
        self._market_prices: dict[str, Decimal] = {}

        if strategy_budgets is not None:
            for name, budget in strategy_budgets.items():
                self._accounts[name] = StrategyAccount(name, budget)

    @property
    def unallocated_cash(self) -> Decimal:
        return self._unallocated_cash

    @property
    def initial_cash(self) -> Decimal:
        allocated = sum((acct.initial_cash for acct in self._accounts.values()), _ZERO)
        return allocated + self._unallocated_cash

    @property
    def total_cash(self) -> Decimal:
        strategy_cash = sum((acct.cash for acct in self._accounts.values()), _ZERO)
        return strategy_cash + self._unallocated_cash

    @property
    def total_realized_pnl(self) -> Decimal:
        return sum((acct.realized_pnl for acct in self._accounts.values()), _ZERO)

    @property
    def total_unrealized_pnl(self) -> Decimal:
        return sum((acct.unrealized_pnl for acct in self._accounts.values()), _ZERO)

    @property
    def total_commissions_paid(self) -> Decimal:
        return sum((acct.commissions_paid for acct in self._accounts.values()), _ZERO)

    @property
    def total_equity(self) -> Decimal:
        strategy_equity = sum((acct.equity for acct in self._accounts.values()), _ZERO)
        return strategy_equity + self._unallocated_cash

    def has_strategy(self, strategy_name: str) -> bool:
        return strategy_name in self._accounts

    def strategy_cash(self, strategy_name: str) -> Decimal:
        return self._get_account(strategy_name).cash

    def strategy_buying_power(self, strategy_name: str) -> Decimal:
        return self._get_account(strategy_name).buying_power

    def strategy_equity(self, strategy_name: str) -> Decimal:
        return self._get_account(strategy_name).equity

    def strategy_quantity(self, strategy_name: str, symbol: str) -> Decimal:
        return self._get_account(strategy_name).quantity_for(symbol)

    def strategy_snapshot(self, strategy_name: str) -> StrategyAccountSnapshot:
        return self._get_account(strategy_name).snapshot()

    def net_quantity(self, symbol: str) -> Decimal:
        return sum((acct.quantity_for(symbol) for acct in self._accounts.values()), _ZERO)

    def allocate_strategy(
        self,
        strategy_name: str,
        amount: Decimal,
        *,
        from_unallocated: bool = False,
    ) -> None:
        check_finite_decimal(amount, "amount")
        if from_unallocated and amount > self._unallocated_cash:
            raise ValueError(
                f"Cannot allocate {amount}; only {self._unallocated_cash} unallocated cash remains."
            )
        acct = self._accounts.get(strategy_name)
        if acct is None:
            self._accounts[strategy_name] = StrategyAccount(strategy_name, amount)
        else:
            acct.credit_budget(amount)
        if from_unallocated:
            self._unallocated_cash -= amount

    def apply_fill(self, fill: FillNotice) -> bool:
        '''Applies a broker fill idempotently; returns False if fill_id was already booked.'''
        if not isinstance(fill, FillNotice):
            raise TypeError(f"fill must be a FillNotice, got {type(fill).__name__}.")
        if fill.fill_id in self._seen_fill_ids:
            return False

        acct = self._accounts.get(fill.strategy_name)
        created_new = False
        if acct is None:
            if not self._allow_unknown_strategies:
                raise KeyError(f"Unknown strategy account: {fill.strategy_name!r}")
            acct = StrategyAccount(fill.strategy_name, _ZERO)
            created_new = True

        acct.apply_fill(fill)
        if created_new:
            self._accounts[fill.strategy_name] = acct
        self._seen_fill_ids.add(fill.fill_id)
        self._market_prices[fill.symbol] = fill.price
        return True

    def mark_to_market(self, symbol: str, price: Decimal) -> None:
        check_non_blank_str(symbol, "symbol")
        check_finite_decimal(price, "price", strictly_positive=True)
        self._market_prices[symbol] = price
        for acct in self._accounts.values():
            acct.mark_to_market(symbol, price)

    def snapshot(self) -> PortfolioSnapshot:
        strategies = MappingProxyType(
            {name: acct.snapshot() for name, acct in self._accounts.items()}
        )
        net_positions = self._build_net_positions(strategies)
        return PortfolioSnapshot(
            initial_cash=self.initial_cash,
            unallocated_cash=self._unallocated_cash,
            cash=self.total_cash,
            equity=self.total_equity,
            realized_pnl=self.total_realized_pnl,
            unrealized_pnl=self.total_unrealized_pnl,
            commissions_paid=self.total_commissions_paid,
            strategies=strategies,
            net_positions=net_positions,
        )

    def _get_account(self, strategy_name: str) -> StrategyAccount:
        acct = self._accounts.get(strategy_name)
        if acct is None:
            raise KeyError(f"Unknown strategy account: {strategy_name!r}")
        return acct

    def _build_net_positions(
        self,
        strategies: Mapping[str, StrategyAccountSnapshot],
    ) -> Mapping[str, NetPositionSnapshot]:
        totals: dict[str, dict[str, Decimal]] = {}
        for acct in strategies.values():
            for symbol, pos in acct.positions.items():
                bucket = totals.get(symbol)
                if bucket is None:
                    bucket = {
                        "quantity": _ZERO,
                        "market_value": _ZERO,
                        "realized_pnl": _ZERO,
                        "unrealized_pnl": _ZERO,
                        "commissions_paid": _ZERO,
                    }
                    totals[symbol] = bucket
                bucket["quantity"] += pos.quantity
                bucket["market_value"] += pos.market_value
                bucket["realized_pnl"] += pos.realized_pnl
                bucket["unrealized_pnl"] += pos.unrealized_pnl
                bucket["commissions_paid"] += pos.commissions_paid

        return MappingProxyType(
            {
                symbol: NetPositionSnapshot(
                    symbol=symbol,
                    quantity=data["quantity"],
                    market_price=self._market_prices.get(symbol, _ZERO),
                    market_value=data["market_value"],
                    realized_pnl=data["realized_pnl"],
                    unrealized_pnl=data["unrealized_pnl"],
                    commissions_paid=data["commissions_paid"],
                )
                for symbol, data in totals.items()
            }
        )
