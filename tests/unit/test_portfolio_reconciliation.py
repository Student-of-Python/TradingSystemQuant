'''
tests/unit/test_portfolio_reconciliation.py
'''
from datetime import datetime, timezone
from decimal import Decimal
import random

import pytest

from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.router import EventRouter
from src.portfolio import (
    BrokerAccountSnapshot,
    DriftDiscrepancy,
    FillNotice,
    FillSide,
    Portfolio,
    PortfolioReconciler,
    PortfolioUpdatedEvent,
    Position,
    ReconciliationDriftEvent,
    ReconciliationPassedEvent,
)
from src.portfolio.manager import PortfolioManager

_UTC = timezone.utc
_TS = datetime(2026, 12, 1, 15, 0, tzinfo=_UTC)


def _fill(
    fill_id: str,
    symbol: str,
    side: FillSide,
    qty: str,
    price: str,
    *,
    strategy: str = "alpha_1",
    commission: str = "0",
) -> FillNotice:
    return FillNotice(
        fill_id=fill_id,
        symbol=symbol,
        side=side,
        quantity=Decimal(qty),
        price=Decimal(price),
        timestamp=_TS,
        strategy_name=strategy,
        commission=Decimal(commission),
    )


def test_reconciler_handles_opposing_strategies_netting_to_zero() -> None:
    portfolio = Portfolio({"alpha_long": Decimal("10000"), "alpha_short": Decimal("10000")})
    portfolio.apply_fill(_fill("f1", "SPY", FillSide.BUY, "50", "500", strategy="alpha_long"))
    portfolio.apply_fill(_fill("f2", "SPY", FillSide.SELL, "50", "500", strategy="alpha_short"))

    # Total cash = 20000, net SPY = 0 (broker omits zero position)
    broker_snap = BrokerAccountSnapshot(cash=Decimal("20000"), positions={}, timestamp=_TS)
    router = EventRouter()
    reconciler = PortfolioReconciler(portfolio, router=router)

    seen: list[ReconciliationPassedEvent] = []
    router.subscribe(ReconciliationPassedEvent, seen.append)

    event = reconciler.reconcile(broker_snap)
    router.drain()

    assert isinstance(event, ReconciliationPassedEvent)
    assert event.cash_delta == Decimal("0")
    assert len(seen) == 1


def test_reconciler_detects_position_and_cash_drift() -> None:
    portfolio = Portfolio({"alpha_1": Decimal("10000")})
    portfolio.apply_fill(_fill("f1", "AAPL", FillSide.BUY, "10", "100", strategy="alpha_1"))

    broker_snap = BrokerAccountSnapshot(
        cash=Decimal("8999.95"),
        positions={"AAPL": Decimal("8"), "QQQ": Decimal("5")},
        timestamp=_TS,
    )
    reconciler = PortfolioReconciler(portfolio, cash_tolerance=Decimal("0.01"))
    event = reconciler.reconcile(broker_snap)

    assert isinstance(event, ReconciliationDriftEvent)
    assert event.cash_delta == Decimal("-0.05")
    by_symbol = {d.symbol: d for d in event.discrepancies}
    assert by_symbol["AAPL"].delta == Decimal("-2")
    assert by_symbol["QQQ"].virtual_quantity == Decimal("0")
    assert by_symbol["QQQ"].delta == Decimal("5")


def test_reconciler_respects_cash_tolerance_when_positions_match() -> None:
    portfolio = Portfolio({"alpha_1": Decimal("10000")})
    portfolio.apply_fill(_fill("f1", "AAPL", FillSide.BUY, "10", "100", strategy="alpha_1"))

    within_tol = BrokerAccountSnapshot(
        cash=Decimal("9000.01"),
        positions={"AAPL": Decimal("10")},
        timestamp=_TS,
    )
    reconciler = PortfolioReconciler(portfolio, cash_tolerance=Decimal("0.01"))
    assert isinstance(reconciler.reconcile(within_tol), ReconciliationPassedEvent)

    beyond_tol = BrokerAccountSnapshot(
        cash=Decimal("9000.02"),
        positions={"AAPL": Decimal("10")},
        timestamp=_TS,
    )
    drift = reconciler.reconcile(beyond_tol)
    assert isinstance(drift, ReconciliationDriftEvent)
    assert drift.discrepancies == ()
    assert drift.cash_delta == Decimal("0.02")


def test_reconciliation_value_and_event_validation() -> None:
    with pytest.raises(InitializationInvalidDataValue):
        DriftDiscrepancy(
            symbol="AAPL",
            virtual_quantity=Decimal("10"),
            broker_quantity=Decimal("10"),
            delta=Decimal("0"),
        )

    with pytest.raises(InitializationInvalidDataValue):
        ReconciliationDriftEvent(
            checked_at=_TS,
            broker_cash=Decimal("100"),
            ledger_cash=Decimal("100"),
            cash_delta=Decimal("0"),
            cash_tolerance=Decimal("0"),
            discrepancies=(),
        )


def test_repeating_decimal_partial_closes_preserve_accounting_identity() -> None:
    portfolio = Portfolio({"s1": Decimal("1000")})
    portfolio.apply_fill(_fill("b1", "AAPL", FillSide.BUY, "1", "100", strategy="s1"))
    portfolio.apply_fill(_fill("b2", "AAPL", FillSide.BUY, "2", "101", strategy="s1"))

    # Close 1 share three times so cost_basis / 3 generates repeating decimals.
    for idx in range(3):
        portfolio.apply_fill(_fill(f"s-{idx}", "AAPL", FillSide.SELL, "1", "105", strategy="s1"))

    assert portfolio.strategy_quantity("s1", "AAPL") == Decimal("0")
    assert portfolio.total_cash == Decimal("1013")
    assert portfolio.total_equity == portfolio.initial_cash + portfolio.total_realized_pnl + portfolio.total_unrealized_pnl


def test_randomized_500_fills_preserve_portfolio_invariants() -> None:
    rng = random.Random(20261201)
    strategies = ("strat_a", "strat_b", "strat_c", "strat_d")
    symbols = ("AAPL", "MSFT", "SPY")
    budgets = {name: Decimal("50000") for name in strategies}
    portfolio = Portfolio(budgets, unallocated_cash=Decimal("25000"))

    seen_ids: list[str] = []
    for step in range(500):
        # Periodically replay an existing fill_id to test idempotency under fuzzing.
        if seen_ids and rng.random() < 0.08:
            replay_id = rng.choice(seen_ids)
            applied = portfolio.apply_fill(
                _fill(replay_id, "AAPL", FillSide.BUY, "1", "100", strategy="strat_a")
            )
            assert applied is False
        else:
            fid = f"fuzz-{step}"
            seen_ids.append(fid)
            strat = rng.choice(strategies)
            sym = rng.choice(symbols)
            side = rng.choice((FillSide.BUY, FillSide.SELL))
            qty = Decimal(str(rng.randint(1, 25))) / Decimal(rng.choice((1, 2, 4)))
            price = Decimal(str(rng.randint(5000, 40000))) / Decimal("100")
            comm = Decimal(str(rng.randint(0, 500))) / Decimal("100")
            assert portfolio.apply_fill(_fill(fid, sym, side, str(qty), str(price), strategy=strat, commission=str(comm)))

        if rng.random() < 0.35:
            sym = rng.choice(symbols)
            mtm_price = Decimal(str(rng.randint(5000, 40000))) / Decimal("100")
            portfolio.mark_to_market(sym, mtm_price)

        snap = portfolio.snapshot()
        # Invariant 1: Sum of virtual strategy positions equals net physical quantity for every symbol.
        for sym in symbols:
            virtual_sum = sum((portfolio.strategy_quantity(s, sym) for s in strategies), Decimal("0"))
            assert virtual_sum == portfolio.net_quantity(sym)

        # Invariant 2: Equity conservation within negligible repeating-decimal division rounding (< 1e-20).
        expected_equity = portfolio.initial_cash + portfolio.total_realized_pnl + portfolio.total_unrealized_pnl
        assert abs(portfolio.total_equity - expected_equity) < Decimal("1e-20")
        assert snap.equity == portfolio.total_equity
        assert snap.cash == portfolio.total_cash
        assert snap.commissions_paid == portfolio.total_commissions_paid


def test_strict_unknown_strategy_does_not_poison_fill_id_deduplication() -> None:
    portfolio = Portfolio({"known": Decimal("5000")}, allow_unknown_strategies=False)
    fill = _fill("f-strict", "AAPL", FillSide.BUY, "2", "100", strategy="late_strat")

    with pytest.raises(KeyError):
        portfolio.apply_fill(fill)

    portfolio.allocate_strategy("late_strat", Decimal("5000"))
    assert portfolio.apply_fill(fill) is True
    assert portfolio.strategy_quantity("late_strat", "AAPL") == Decimal("2")


def test_portfolio_manager_emits_updates_and_rejects_bad_events() -> None:
    from dataclasses import dataclass
    from src.core.base_event import BaseEvent

    @dataclass(frozen=True)
    class FakeFillPayload:
        fill_id: str
        price: Decimal
        quantity: Decimal
        timestamp: datetime

    @dataclass(frozen=True)
    class FakeFillEvent(BaseEvent):
        fill: FakeFillPayload
        symbol: str | None = "AAPL"
        side: str | None = "BUY"
        strategy_name: str | None = "alpha"

    @dataclass(frozen=True)
    class FakeBarEvent(BaseEvent):
        symbol: str
        close: object

    portfolio = Portfolio({"alpha": Decimal("10000")})
    manager = PortfolioManager(
        portfolio,
        bar_event_type=FakeBarEvent,
        fill_event_type=FakeFillEvent,
        emit_updates=True,
    )
    router1 = EventRouter()
    router2 = EventRouter()
    manager.register_subscriptions(router1)
    manager.register_subscriptions(router1)
    with pytest.raises(RuntimeError):
        manager.register_subscriptions(router2)

    updates: list[PortfolioUpdatedEvent] = []
    router1.subscribe(PortfolioUpdatedEvent, updates.append)

    good_fill = FakeFillEvent(
        fill=FakeFillPayload(fill_id="f1", price=Decimal("100"), quantity=Decimal("5"), timestamp=_TS)
    )
    router1.publish(good_fill)
    router1.drain()
    assert len(updates) == 1
    assert updates[0].strategy_cash == Decimal("9500")
    assert updates[0].net_quantity == Decimal("5")

    with pytest.raises(ValueError, match="side"):
        manager.on_fill(
            FakeFillEvent(
                fill=FakeFillPayload(fill_id="f2", price=Decimal("100"), quantity=Decimal("1"), timestamp=_TS),
                side=None,
            )
        )

    with pytest.raises(InitializationInvalidDataValue):
        manager.on_market_bar(FakeBarEvent(symbol="AAPL", close=True))
