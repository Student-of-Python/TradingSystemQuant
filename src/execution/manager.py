'''
src/execution/manager.py

ExecutionManager: translates approved signals into idempotent Orders, submits them via BrokerPort,
and publishes lifecycle and FillEvents onto the EventRouter.
'''
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any
import uuid

from src.core.base_event import BaseEvent
from src.core.protocols import Subscribable
from src.core.router import EventRouter
from src.execution.domain.enums import OrderSide, OrderStatus
from src.execution.domain.errors import DuplicateFillError, OrderError
from src.execution.domain.events import (
    FillEvent,
    OrderCanceledEvent,
    OrderRejectedEvent,
    OrderSubmittedEvent,
)
from src.execution.domain.fill import Fill
from src.execution.domain.order import Order, make_client_order_id
from src.execution.ports import BrokerPort


def _resolve_default_approved_event_type() -> type[BaseEvent] | None:
    try:
        from src.risk.domain.events import RiskApprovedEvent
    except ImportError:
        return None
    if isinstance(RiskApprovedEvent, type) and issubclass(RiskApprovedEvent, BaseEvent):
        return RiskApprovedEvent
    return None


@dataclass(frozen=True, slots=True)
class _OrderMeta:
    signal_id: uuid.UUID
    strategy_name: str


class ExecutionManager(Subscribable):
    '''Coordinates approved signal execution, idempotency, fills, and order status updates.'''

    def __init__(
        self,
        broker: BrokerPort,
        *,
        portfolio_reader: Any | None = None,
        approved_event_type: type[BaseEvent] | None = None,
        default_commission: Decimal = Decimal("0"),
    ) -> None:
        self._broker = broker
        self._portfolio_reader = portfolio_reader
        self._approved_event_type = (
            approved_event_type
            if approved_event_type is not None
            else _resolve_default_approved_event_type()
        )
        self._default_commission = default_commission
        self._orders: dict[uuid.UUID, Order] = {}
        self._meta: dict[uuid.UUID, _OrderMeta] = {}
        self._router: EventRouter | None = None

    @property
    def orders(self) -> Mapping[uuid.UUID, Order]:
        return MappingProxyType(dict(self._orders))

    def get_order(self, client_order_id: uuid.UUID) -> Order | None:
        return self._orders.get(client_order_id)

    def register_subscriptions(self, router: EventRouter) -> None:
        if self._router is router:
            return
        if self._router is not None:
            raise RuntimeError("ExecutionManager is already registered with a different router.")
        if self._approved_event_type is None:
            raise RuntimeError("approved_event_type must be provided until RiskApprovedEvent is available.")
        self._router = router
        router.subscribe(self._approved_event_type, self.on_risk_approved)

    def on_risk_approved(self, event: Any) -> Order | None:
        signal = getattr(event, "signal", event)
        client_order_id = make_client_order_id(signal.event_id)
        if client_order_id in self._orders:
            return self._orders[client_order_id]

        resolved = self._resolve_side_and_quantity(signal)
        if resolved is None:
            return None
        side, quantity, reject_reason = resolved

        if reject_reason is not None:
            order = Order.for_signal(
                signal_id=signal.event_id,
                symbol=signal.symbol,
                side=side,
                quantity=signal.units,
                created_at=signal.created_at,
                expected_price=getattr(signal, "price", None),
            )
            self._orders[order.client_order_id] = order
            self._meta[order.client_order_id] = _OrderMeta(
                signal_id=signal.event_id,
                strategy_name=signal.strategy_name,
            )
            self._reject_and_publish(order, reject_reason)
            return order

        order = Order.for_signal(
            signal_id=signal.event_id,
            symbol=signal.symbol,
            side=side,
            quantity=quantity,
            created_at=signal.created_at,
            expected_price=getattr(signal, "price", None),
        )
        self._orders[order.client_order_id] = order
        self._meta[order.client_order_id] = _OrderMeta(
            signal_id=signal.event_id,
            strategy_name=signal.strategy_name,
        )

        try:
            result = self._broker.submit_order(order)
        except Exception as exc:
            self._reject_and_publish(order, f"Broker raised {type(exc).__name__}: {exc}")
            return order

        if not result.is_success or result.value is None:
            reason = result.error.msg if result.error is not None else "Unknown broker submission failure"
            self._reject_and_publish(order, reason)
            return order

        submission = result.value
        if submission.status == OrderStatus.REJECTED:
            self._reject_and_publish(order, submission.reject_reason or "Rejected by broker")
            return order

        order.mark_submitted(submission.broker_order_id)
        self._publish(
            OrderSubmittedEvent(
                client_order_id=order.client_order_id,
                signal_id=signal.event_id,
                broker_order_id=submission.broker_order_id,
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                order_type=order.order_type,
                strategy_name=signal.strategy_name,
            )
        )

        for fill in submission.fills:
            self.apply_broker_fill(fill)

        return order

    def apply_broker_fill(
        self,
        fill: Fill,
        *,
        commission: Decimal | None = None,
    ) -> bool:
        order = self._orders.get(fill.client_order_id)
        if order is None:
            raise KeyError(f"Unknown order for fill: {fill.client_order_id}")

        try:
            order.apply_fill(fill)
        except DuplicateFillError:
            return False

        meta = self._meta[order.client_order_id]
        applied_commission = commission if commission is not None else self._default_commission
        self._publish(
            FillEvent(
                fill=fill,
                symbol=order.symbol,
                side=order.side,
                strategy_name=meta.strategy_name,
                commission=applied_commission,
            )
        )
        return True

    def cancel_order(self, client_order_id: uuid.UUID) -> bool:
        order = self._orders.get(client_order_id)
        if order is None or order.is_terminal:
            return False

        result = self._broker.cancel_order(client_order_id, order.broker_order_id)
        if not result.is_success:
            return False

        order.mark_canceled()
        meta = self._meta[client_order_id]
        self._publish(
            OrderCanceledEvent(
                client_order_id=order.client_order_id,
                signal_id=meta.signal_id,
                symbol=order.symbol,
                side=order.side,
                filled_quantity=order.filled_quantity,
                remaining_quantity=order.remaining_quantity,
                strategy_name=meta.strategy_name,
            )
        )
        return True

    def sync_order(self, client_order_id: uuid.UUID) -> OrderStatus | None:
        order = self._orders.get(client_order_id)
        if order is None:
            return None

        result = self._broker.get_order_status(client_order_id, order.broker_order_id)
        if not result.is_success or result.value is None:
            return None

        update = result.value
        for fill in update.fills:
            try:
                self.apply_broker_fill(fill)
            except OrderError:
                pass

        meta = self._meta[client_order_id]
        if update.status == OrderStatus.CANCELED and not order.is_terminal:
            order.mark_canceled()
            self._publish(
                OrderCanceledEvent(
                    client_order_id=order.client_order_id,
                    signal_id=meta.signal_id,
                    symbol=order.symbol,
                    side=order.side,
                    filled_quantity=order.filled_quantity,
                    remaining_quantity=order.remaining_quantity,
                    strategy_name=meta.strategy_name,
                )
            )
        elif update.status == OrderStatus.REJECTED and not order.is_terminal:
            self._reject_and_publish(order, update.reject_reason or "Rejected by broker")

        return order.status

    def _resolve_side_and_quantity(
        self,
        signal: Any,
    ) -> tuple[OrderSide, Decimal, str | None] | None:
        raw_action = signal.action.value if isinstance(signal.action, Enum) else str(signal.action)
        if raw_action == "HOLD":
            return None
        if raw_action == "BUY":
            return (OrderSide.BUY, signal.units, None)
        if raw_action == "SELL":
            return (OrderSide.SELL, signal.units, None)
        if raw_action == "LIQUIDATE":
            if self._portfolio_reader is None:
                return (
                    OrderSide.SELL,
                    signal.units,
                    "Cannot resolve LIQUIDATE quantity without a PortfolioReader.",
                )
            qty = self._portfolio_reader.strategy_quantity(signal.strategy_name, signal.symbol)
            if qty == Decimal("0"):
                return None
            side = OrderSide.SELL if qty > 0 else OrderSide.BUY
            return (side, abs(qty), None)
        return (OrderSide.BUY, signal.units, f"Unsupported signal action: {raw_action!r}")

    def _reject_and_publish(self, order: Order, reason: str) -> None:
        if not order.is_terminal:
            order.mark_rejected(reason)
        meta = self._meta[order.client_order_id]
        self._publish(
            OrderRejectedEvent(
                client_order_id=order.client_order_id,
                signal_id=meta.signal_id,
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                strategy_name=meta.strategy_name,
                reason=reason,
            )
        )

    def _publish(self, event: BaseEvent) -> None:
        if self._router is not None:
            self._router.publish(event)
