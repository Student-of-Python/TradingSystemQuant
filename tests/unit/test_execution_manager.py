'''
tests/unit/test_execution_manager.py
'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import uuid

import pytest

from src.core.results import ErrorCode
from src.core.router import EventRouter
from src.execution.adapters.alpaca_broker import AlpacaBrokerAdapter
from src.execution.adapters.fake_broker import FakeBroker
from src.execution.domain.enums import OrderSide, OrderStatus, OrderType
from src.execution.domain.events import (
    FillEvent,
    OrderCanceledEvent,
    OrderRejectedEvent,
    OrderSubmittedEvent,
)
from src.execution.domain.fill import Fill
from src.execution.domain.order import Order, make_client_order_id
from src.execution.manager import ExecutionManager
from src.portfolio.domain.ledger import Portfolio
from src.risk.domain.events import RiskApprovedEvent
from src.risk.domain.rules import MaxUnitSizeRule
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent

_UTC = timezone.utc
_TS = datetime(2026, 12, 1, 14, 30, tzinfo=_UTC)


def _signal(
    *,
    symbol: str = "AAPL",
    action: StrategyAction = StrategyAction.BUY,
    units: str = "10",
    price: str = "150.00",
    strategy_name: str = "sma_20_50",
) -> SignalEvent:
    return SignalEvent(
        created_at=_TS,
        symbol=symbol,
        action=action,
        units=Decimal(units),
        confidence=Decimal("1"),
        strategy_name=strategy_name,
        price=Decimal(price),
    )


def _approved(signal: SignalEvent | None = None) -> RiskApprovedEvent:
    sig = signal if signal is not None else _signal()
    return RiskApprovedEvent(
        signal=sig,
        rules_checked=(MaxUnitSizeRule(Decimal("100")),),
    )


def test_execution_events_validate_fields() -> None:
    order_id = uuid.uuid4()
    sig_id = uuid.uuid4()
    fill = Fill(fill_id="f1", client_order_id=order_id, price=Decimal("100"), quantity=Decimal("5"), timestamp=_TS)

    with pytest.raises(ValueError, match="broker_order_id"):
        OrderSubmittedEvent(
            client_order_id=order_id,
            signal_id=sig_id,
            broker_order_id="   ",
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("5"),
            strategy_name="s1",
        )

    with pytest.raises(ValueError, match="commission"):
        FillEvent(
            fill=fill,
            symbol="AAPL",
            side=OrderSide.BUY,
            strategy_name="s1",
            commission=Decimal("-0.01"),
        )

    with pytest.raises(TypeError, match="side must be OrderSide"):
        OrderRejectedEvent(
            client_order_id=order_id,
            signal_id=sig_id,
            symbol="AAPL",
            side="BUY",  # type: ignore[arg-type]
            quantity=Decimal("5"),
            strategy_name="s1",
            reason="nope",
        )

    canceled = OrderCanceledEvent(
        client_order_id=order_id,
        signal_id=sig_id,
        symbol="AAPL",
        side=OrderSide.SELL,
        filled_quantity=Decimal("0"),
        remaining_quantity=Decimal("5"),
        strategy_name="s1",
    )
    assert canceled.remaining_quantity == Decimal("5")


def test_execution_manager_submits_and_fills_approved_signal() -> None:
    router = EventRouter()
    broker = FakeBroker(initial_cash=Decimal("10000"), clock=lambda: _TS)
    manager = ExecutionManager(broker, default_commission=Decimal("1.50"))
    manager.register_subscriptions(router)

    submitted: list[OrderSubmittedEvent] = []
    fills: list[FillEvent] = []
    router.subscribe(OrderSubmittedEvent, submitted.append)
    router.subscribe(FillEvent, fills.append)

    approved = _approved()
    router.publish(approved)
    router.drain()

    assert len(submitted) == 1
    assert len(fills) == 1
    assert fills[0].symbol == "AAPL"
    assert fills[0].side == OrderSide.BUY
    assert fills[0].strategy_name == "sma_20_50"
    assert fills[0].commission == Decimal("1.50")

    order = manager.get_order(make_client_order_id(approved.signal.event_id))
    assert order is not None
    assert order.status == OrderStatus.FILLED
    assert broker.positions["AAPL"] == Decimal("10")
    assert broker.cash == Decimal("8500.00")


def test_execution_manager_is_idempotent_on_duplicate_approval_and_fill_replay() -> None:
    router = EventRouter()
    broker = FakeBroker(clock=lambda: _TS)
    manager = ExecutionManager(broker)
    manager.register_subscriptions(router)

    submitted: list[OrderSubmittedEvent] = []
    fills: list[FillEvent] = []
    router.subscribe(OrderSubmittedEvent, submitted.append)
    router.subscribe(FillEvent, fills.append)

    sig = _signal()
    router.publish(_approved(sig), _approved(sig))
    router.drain()

    assert len(broker.submitted_order_ids) == 1
    assert len(submitted) == 1
    assert len(fills) == 1

    # Replaying the exact same Fill object must be safely ignored.
    assert manager.apply_broker_fill(fills[0].fill) is False
    router.drain()
    assert len(fills) == 1


def test_execution_manager_handles_broker_rejections_and_connection_errors() -> None:
    router = EventRouter()
    broker = FakeBroker(fill_mode="reject", reject_reason="Market closed", clock=lambda: _TS)
    manager = ExecutionManager(broker)
    manager.register_subscriptions(router)

    rejected: list[OrderRejectedEvent] = []
    router.subscribe(OrderRejectedEvent, rejected.append)

    s1 = _signal()
    router.publish(_approved(s1))
    router.drain()

    assert len(rejected) == 1
    assert rejected[0].reason == "Market closed"
    assert manager.get_order(make_client_order_id(s1.event_id)).status == OrderStatus.REJECTED  # type: ignore[union-attr]

    broker.set_fill_mode("connection_error")
    s2 = _signal()
    router.publish(_approved(s2))
    router.drain()

    assert len(rejected) == 2
    assert "timeout" in rejected[1].reason.lower()
    assert manager.get_order(make_client_order_id(s2.event_id)).status == OrderStatus.REJECTED  # type: ignore[union-attr]


def test_execution_manager_handles_broker_exception_without_crashing_router() -> None:
    class ExplodingBroker:
        def submit_order(self, order: Order):
            raise RuntimeError("socket reset")

        def cancel_order(self, client_order_id, broker_order_id=None):
            raise NotImplementedError

        def get_order_status(self, client_order_id, broker_order_id=None):
            raise NotImplementedError

    router = EventRouter()
    manager = ExecutionManager(ExplodingBroker())
    manager.register_subscriptions(router)

    rejected: list[OrderRejectedEvent] = []
    router.subscribe(OrderRejectedEvent, rejected.append)

    router.publish(_approved())
    router.drain()

    assert router._errors == []
    assert len(rejected) == 1
    assert "RuntimeError" in rejected[0].reason


def test_execution_manager_partial_fill_sync_and_remainder_cancel() -> None:
    router = EventRouter()
    broker = FakeBroker(fill_mode="partial", partial_ratios=(Decimal("0.4"), Decimal("0.6")), clock=lambda: _TS)
    manager = ExecutionManager(broker)
    manager.register_subscriptions(router)

    fills: list[FillEvent] = []
    canceled: list[OrderCanceledEvent] = []
    router.subscribe(FillEvent, fills.append)
    router.subscribe(OrderCanceledEvent, canceled.append)

    sig = _signal(units="10", price="100")
    router.publish(_approved(sig))
    router.drain()

    cid = make_client_order_id(sig.event_id)
    order = manager.get_order(cid)
    assert order is not None
    assert order.status == OrderStatus.PARTIALLY_FILLED
    assert order.filled_quantity == Decimal("4")

    # Delayed second partial arrives on broker before cancel.
    broker.add_fill(cid, Decimal("2"), Decimal("101"))
    assert manager.sync_order(cid) == OrderStatus.PARTIALLY_FILLED
    router.drain()
    assert order.filled_quantity == Decimal("6")
    assert len(fills) == 2

    # Cancel remaining 4 shares; earlier partial fills stay intact.
    assert manager.cancel_order(cid) is True
    router.drain()
    assert order.status == OrderStatus.CANCELED
    assert len(canceled) == 1
    assert canceled[0].filled_quantity == Decimal("6")
    assert canceled[0].remaining_quantity == Decimal("4")
    assert manager.cancel_order(cid) is False


def test_execution_manager_resolves_liquidate_and_hold_actions() -> None:
    router = EventRouter()
    broker = FakeBroker(clock=lambda: _TS)
    portfolio = Portfolio({"alpha_1": Decimal("10000")})
    manager = ExecutionManager(broker, portfolio_reader=portfolio)
    manager.register_subscriptions(router)

    # First buy 10 AAPL via pipeline/portfolio sync.
    buy_sig = _signal(action=StrategyAction.BUY, units="10", price="100", strategy_name="alpha_1")
    router.publish(_approved(buy_sig))
    router.drain()
    assert len(broker.submitted_order_ids) == 1

    # Simulate portfolio booking the buy fill.
    from src.portfolio.domain.value import FillNotice, FillSide

    portfolio.apply_fill(
        FillNotice(
            fill_id="f-buy",
            symbol="AAPL",
            side=FillSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("100"),
            timestamp=_TS,
            strategy_name="alpha_1",
        )
    )

    # HOLD emits zero orders.
    router.publish(_approved(_signal(action=StrategyAction.HOLD, strategy_name="alpha_1")))
    router.drain()
    assert len(broker.submitted_order_ids) == 1

    # LIQUIDATE closes the +10 long position via a SELL order of 10 shares.
    liq_sig = _signal(action=StrategyAction.LIQUIDATE, units="1", price="110", strategy_name="alpha_1")
    router.publish(_approved(liq_sig))
    router.drain()

    liq_order = manager.get_order(make_client_order_id(liq_sig.event_id))
    assert liq_order is not None
    assert liq_order.side == OrderSide.SELL
    assert liq_order.quantity == Decimal("10")
    assert liq_order.status == OrderStatus.FILLED


def test_execution_manager_rejects_liquidate_without_portfolio_reader_and_duplicate_router() -> None:
    router1 = EventRouter()
    router2 = EventRouter()
    manager = ExecutionManager(FakeBroker(clock=lambda: _TS))
    manager.register_subscriptions(router1)
    manager.register_subscriptions(router1)  # idempotent
    with pytest.raises(RuntimeError):
        manager.register_subscriptions(router2)

    rejected: list[OrderRejectedEvent] = []
    router1.subscribe(OrderRejectedEvent, rejected.append)

    router1.publish(_approved(_signal(action=StrategyAction.LIQUIDATE)))
    router1.drain()
    assert len(rejected) == 1
    assert "PortfolioReader" in rejected[0].reason


def test_alpaca_broker_adapter_translates_orders_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    # Provide lightweight fake alpaca.trading modules so lazy import runs offline without SDK installed.
    alpaca_pkg = types.ModuleType("alpaca")
    trading_pkg = types.ModuleType("alpaca.trading")
    enums_mod = types.ModuleType("alpaca.trading.enums")
    requests_mod = types.ModuleType("alpaca.trading.requests")

    class FakeAlpacaSide:
        BUY = "buy"
        SELL = "sell"

    class FakeTIF:
        DAY = "day"

    class FakeMarketOrderRequest:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    enums_mod.OrderSide = FakeAlpacaSide  # type: ignore[attr-defined]
    enums_mod.TimeInForce = FakeTIF  # type: ignore[attr-defined]
    requests_mod.MarketOrderRequest = FakeMarketOrderRequest  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "alpaca", alpaca_pkg)
    monkeypatch.setitem(sys.modules, "alpaca.trading", trading_pkg)
    monkeypatch.setitem(sys.modules, "alpaca.trading.enums", enums_mod)
    monkeypatch.setitem(sys.modules, "alpaca.trading.requests", requests_mod)

    class FakeTradingClient:
        def __init__(self) -> None:
            self.requests = []
            self.raise_on_submit = False

        def submit_order(self, order_data):
            if self.raise_on_submit:
                raise TimeoutError("gateway timeout")
            self.requests.append(order_data)
            return SimpleNamespace(
                id="alp-123",
                status="filled",
                filled_qty="10",
                filled_avg_price="150.25",
                filled_at=_TS - timedelta(hours=0),
            )

        def cancel_order_by_id(self, order_id: str) -> None:
            self.canceled = order_id

        def get_order_by_id(self, order_id: str):
            return SimpleNamespace(id=order_id, status="partially_filled", filled_qty="4", filled_avg_price="150.10")

    client = FakeTradingClient()
    adapter = AlpacaBrokerAdapter("k", "s", client=client)
    order = Order.for_signal(
        signal_id=uuid.uuid4(),
        symbol="AAPL",
        side=OrderSide.BUY,
        quantity=Decimal("10"),
        created_at=_TS,
        expected_price=Decimal("150"),
    )

    sub_res = adapter.submit_order(order)
    assert sub_res.is_success
    assert sub_res.value is not None
    assert sub_res.value.broker_order_id == "alp-123"
    assert sub_res.value.status == OrderStatus.FILLED
    assert sub_res.value.fills[0].price == Decimal("150.25")
    assert client.requests[0].kwargs["client_order_id"] == str(order.client_order_id)

    status_res = adapter.get_order_status(order.client_order_id, "alp-123")
    assert status_res.is_success and status_res.value is not None
    assert status_res.value.status == OrderStatus.PARTIALLY_FILLED

    cancel_res = adapter.cancel_order(order.client_order_id, "alp-123")
    assert cancel_res.is_success and cancel_res.value == OrderStatus.CANCELED

    client.raise_on_submit = True
    err_res = adapter.submit_order(order)
    assert not err_res.is_success
    assert err_res.error is not None
    assert err_res.error.code == ErrorCode.CONNECTION_FAILURE
