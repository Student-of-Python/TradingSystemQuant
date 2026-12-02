from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import uuid
import pytest

from src.core.base_event import BaseEvent
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.router import EventRouter
from src.portfolio import (
    FillNotice,
    FillSide,
    Portfolio,
    PortfolioManager,
    Position,
)

_UTC = timezone.utc


def _fill(
    fill_id: str,
    symbol: str,
    side: FillSide,
    qty: str,
    price: str,
    *,
    strategy: str = "sma_20_50",
    commission: str = "0",
) -> FillNotice:
    return FillNotice(
        fill_id=fill_id,
        symbol=symbol,
        side=side,
        quantity=Decimal(qty),
        price=Decimal(price),
        timestamp=datetime(2026, 11, 30, 14, 30, tzinfo=_UTC),
        strategy_name=strategy,
        commission=Decimal(commission),
    )


def test_fill_notice_validation() -> None:
    with pytest.raises(InitializationInvalidDataValue):
        FillNotice(
            fill_id=" ",
            symbol="AAPL",
            side=FillSide.BUY,
            quantity=Decimal("1"),
            price=Decimal("100"),
            timestamp=datetime(2026, 11, 30, 14, 30, tzinfo=_UTC),
            strategy_name="s1",
        )

    with pytest.raises(InitializationInvalidDataValue):
        FillNotice(
            fill_id="f1",
            symbol="AAPL",
            side=FillSide.BUY,
            quantity=Decimal("0"),
            price=Decimal("100"),
            timestamp=datetime(2026, 11, 30, 14, 30, tzinfo=_UTC),
            strategy_name="s1",
        )

    with pytest.raises(InitializationInvalidDataValue):
        FillNotice(
            fill_id="f1",
            symbol="AAPL",
            side=FillSide.BUY,
            quantity=Decimal("1"),
            price=Decimal("100"),
            timestamp=datetime(2026, 11, 30, 14, 30),
            strategy_name="s1",
        )


def test_position_exact_cost_basis_avoids_repeating_decimal_drift() -> None:
    pos = Position("AAPL")
    pos.apply_fill(_fill("f1", "AAPL", FillSide.BUY, "1", "100"))
    pos.apply_fill(_fill("f2", "AAPL", FillSide.BUY, "2", "101"))

    assert pos.quantity == Decimal("3")
    pos.apply_fill(_fill("f3", "AAPL", FillSide.SELL, "3", "105"))

    assert pos.quantity == Decimal("0")
    assert pos.avg_entry_price == Decimal("0")
    assert pos.realized_pnl == Decimal("13")
    assert pos.unrealized_pnl == Decimal("0")


def test_position_short_and_flip_math() -> None:
    pos = Position("MSFT")

    cash1 = pos.apply_fill(_fill("f1", "MSFT", FillSide.SELL, "10", "100", commission="1"))
    assert cash1 == Decimal("999")
    assert pos.quantity == Decimal("-10")
    assert pos.realized_pnl == Decimal("-1")

    pos.mark_to_market(Decimal("95"))
    assert pos.unrealized_pnl == Decimal("50")
    assert pos.market_value == Decimal("-950")

    cash2 = pos.apply_fill(_fill("f2", "MSFT", FillSide.BUY, "15", "90", commission="2"))
    assert cash2 == Decimal("-1352")
    assert pos.quantity == Decimal("5")
    assert pos.avg_entry_price == Decimal("90")
    assert pos.realized_pnl == Decimal("97")
    assert pos.unrealized_pnl == Decimal("0")


def test_position_long_to_short_flip_and_partial_close() -> None:
    pos = Position("NVDA")
    pos.apply_fill(_fill("f1", "NVDA", FillSide.BUY, "10", "50"))
    pos.apply_fill(_fill("f2", "NVDA", FillSide.SELL, "4", "60"))

    assert pos.quantity == Decimal("6")
    assert pos.avg_entry_price == Decimal("50")
    assert pos.realized_pnl == Decimal("40")

    pos.apply_fill(_fill("f3", "NVDA", FillSide.SELL, "10", "70"))
    assert pos.quantity == Decimal("-4")
    assert pos.avg_entry_price == Decimal("70")
    assert pos.realized_pnl == Decimal("160")


def test_portfolio_isolates_strategy_allowances_and_aggregates_net_positions() -> None:
    portfolio = Portfolio(
        {"alpha_a": Decimal("10000"), "alpha_b": Decimal("5000")},
        unallocated_cash=Decimal("2000"),
    )

    assert portfolio.initial_cash == Decimal("17000")
    assert portfolio.strategy_cash("alpha_a") == Decimal("10000")
    assert portfolio.strategy_cash("alpha_b") == Decimal("5000")

    portfolio.apply_fill(_fill("f1", "AAPL", FillSide.BUY, "10", "100", strategy="alpha_a", commission="2"))
    assert portfolio.strategy_cash("alpha_a") == Decimal("8998")
    assert portfolio.strategy_cash("alpha_b") == Decimal("5000")

    portfolio.apply_fill(_fill("f2", "AAPL", FillSide.SELL, "4", "105", strategy="alpha_b", commission="1"))
    assert portfolio.strategy_cash("alpha_b") == Decimal("5419")

    assert portfolio.strategy_quantity("alpha_a", "AAPL") == Decimal("10")
    assert portfolio.strategy_quantity("alpha_b", "AAPL") == Decimal("-4")
    assert portfolio.net_quantity("AAPL") == Decimal("6")

    portfolio.mark_to_market("AAPL", Decimal("110"))

    assert portfolio.strategy_equity("alpha_a") == Decimal("10098")
    assert portfolio.strategy_equity("alpha_b") == Decimal("4979")
    assert portfolio.total_equity == (
        portfolio.initial_cash + portfolio.total_realized_pnl + portfolio.total_unrealized_pnl
    )

    snap = portfolio.snapshot()
    assert snap.net_positions["AAPL"].quantity == Decimal("6")
    assert snap.net_positions["AAPL"].market_value == Decimal("660")


def test_portfolio_allows_negative_cash_on_slippage_and_deduplicates_fills() -> None:
    portfolio = Portfolio({"s1": Decimal("1000")})

    applied_first = portfolio.apply_fill(_fill("dup-1", "SPY", FillSide.BUY, "10", "105", strategy="s1"))
    applied_second = portfolio.apply_fill(_fill("dup-1", "SPY", FillSide.BUY, "10", "105", strategy="s1"))

    assert applied_first is True
    assert applied_second is False
    assert portfolio.strategy_cash("s1") == Decimal("-50")
    assert portfolio.strategy_buying_power("s1") == Decimal("0")
    assert portfolio.strategy_equity("s1") == Decimal("1000")


def test_portfolio_orphan_fill_and_budget_allocation() -> None:
    portfolio = Portfolio({"s1": Decimal("1000")}, unallocated_cash=Decimal("500"))

    portfolio.allocate_strategy("s1", Decimal("200"), from_unallocated=True)
    assert portfolio.strategy_cash("s1") == Decimal("1200")
    assert portfolio.unallocated_cash == Decimal("300")

    with pytest.raises(ValueError):
        portfolio.allocate_strategy("s1", Decimal("400"), from_unallocated=True)

    portfolio.apply_fill(_fill("f-orphan", "QQQ", FillSide.BUY, "2", "400", strategy="orphan_strat"))
    assert portfolio.has_strategy("orphan_strat") is True
    assert portfolio.strategy_cash("orphan_strat") == Decimal("-800")
    assert portfolio.strategy_equity("orphan_strat") == Decimal("0")


def test_portfolio_manager_wires_events_through_router() -> None:
    @dataclass(frozen=True)
    class InnerFill:
        fill_id: str
        client_order_id: uuid.UUID
        price: Decimal
        quantity: Decimal
        timestamp: datetime

    @dataclass(frozen=True)
    class StubFillEvent(BaseEvent):
        fill: InnerFill
        symbol: str
        side: str
        strategy_name: str
        commission: Decimal = Decimal("0")

    @dataclass(frozen=True)
    class InnerBar:
        symbol: str
        close: Decimal

    @dataclass(frozen=True)
    class StubBarEvent(BaseEvent):
        bar: InnerBar

    portfolio = Portfolio({"sma_20": Decimal("10000")})
    manager = PortfolioManager(
        portfolio,
        bar_event_type=StubBarEvent,
        fill_event_type=StubFillEvent,
    )
    router = EventRouter()
    manager.register_subscriptions(router)

    fill_event = StubFillEvent(
        fill=InnerFill(
            fill_id="brk-101",
            client_order_id=uuid.uuid4(),
            price=Decimal("200"),
            quantity=Decimal("10"),
            timestamp=datetime(2026, 11, 30, 15, 0, tzinfo=_UTC),
        ),
        symbol="AAPL",
        side="BUY",
        strategy_name="sma_20",
        commission=Decimal("5"),
    )
    bar_event = StubBarEvent(bar=InnerBar(symbol="AAPL", close=Decimal("215")))

    router.publish(fill_event, bar_event)
    assert router.drain() == 2

    assert portfolio.strategy_cash("sma_20") == Decimal("7995")
    assert portfolio.strategy_quantity("sma_20", "AAPL") == Decimal("10")
    assert portfolio.strategy_equity("sma_20") == Decimal("10145")
    assert portfolio.total_unrealized_pnl == Decimal("150")
    assert portfolio.total_realized_pnl == Decimal("-5")
    assert portfolio.total_equity == (
        portfolio.initial_cash + portfolio.total_realized_pnl + portfolio.total_unrealized_pnl
    )
