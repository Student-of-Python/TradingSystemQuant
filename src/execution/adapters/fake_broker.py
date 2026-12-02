'''
src/execution/adapters/fake_broker.py

Stateful in-memory fake broker for unit tests, pipeline integration, and chaos testing.
'''
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from types import MappingProxyType
from typing import Literal
import uuid

from src.core.results import Error, ErrorCode, Result
from src.execution.domain.enums import OrderSide, OrderStatus
from src.execution.domain.fill import Fill
from src.execution.domain.order import Order
from src.execution.ports import BrokerOrderUpdate, BrokerSubmission

FillMode = Literal["immediate", "partial", "pending", "reject", "connection_error"]
_ZERO = Decimal("0")


@dataclass
class _BrokerOrderRecord:
    order: Order
    broker_order_id: str
    status: OrderStatus
    fills: list[Fill]
    submission: BrokerSubmission
    reject_reason: str | None = None


class FakeBroker:
    '''In-memory BrokerPort fake supporting immediate/partial/delayed fills, rejects, and errors.'''

    def __init__(
        self,
        *,
        initial_cash: Decimal = Decimal("100000"),
        prices: Mapping[str, Decimal] | None = None,
        fill_mode: FillMode = "immediate",
        partial_ratios: tuple[Decimal, ...] = (Decimal("0.4"), Decimal("0.6")),
        reject_reason: str = "Broker rejected order",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._cash = initial_cash
        self._prices: dict[str, Decimal] = dict(prices) if prices is not None else {}
        self._fill_mode: FillMode = fill_mode
        self._partial_ratios = partial_ratios
        self._reject_reason = reject_reason
        self._clock = clock if clock is not None else (lambda: datetime.now(timezone.utc))

        self._orders: dict[uuid.UUID, _BrokerOrderRecord] = {}
        self._submitted_order_ids: list[uuid.UUID] = []
        self._positions: dict[str, Decimal] = {}
        self._next_seq = 1

    @property
    def cash(self) -> Decimal:
        return self._cash

    @property
    def positions(self) -> Mapping[str, Decimal]:
        return MappingProxyType(dict(self._positions))

    @property
    def submitted_order_ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(self._submitted_order_ids)

    def set_price(self, symbol: str, price: Decimal) -> None:
        self._prices[symbol] = price

    def set_fill_mode(self, mode: FillMode, *, reject_reason: str | None = None) -> None:
        self._fill_mode = mode
        if reject_reason is not None:
            self._reject_reason = reject_reason

    def submit_order(self, order: Order) -> Result[BrokerSubmission]:
        existing = self._orders.get(order.client_order_id)
        if existing is not None:
            return Result.successful(existing.submission)

        if self._fill_mode == "connection_error":
            return Result.failure(  # type: ignore[return-value]
                Error.connection_failed("Simulated broker connection timeout", {"symbol": order.symbol})
            )

        broker_id = f"brk-{self._next_seq}"
        self._next_seq += 1
        self._submitted_order_ids.append(order.client_order_id)

        if self._fill_mode == "reject":
            submission = BrokerSubmission(
                broker_order_id=broker_id,
                status=OrderStatus.REJECTED,
                reject_reason=self._reject_reason,
            )
            self._orders[order.client_order_id] = _BrokerOrderRecord(
                order=order,
                broker_order_id=broker_id,
                status=OrderStatus.REJECTED,
                fills=[],
                submission=submission,
                reject_reason=self._reject_reason,
            )
            return Result.successful(submission)

        fills: list[Fill] = []
        status = OrderStatus.SUBMITTED
        fill_price = self._resolve_fill_price(order)

        if self._fill_mode == "immediate":
            if fill_price is None:
                return Result.failure(  # type: ignore[return-value]
                    Error(code=ErrorCode.INVALID_DATA, msg=f"No price available for {order.symbol}", details=None)
                )
            fill = self._make_fill(order, fill_price, order.quantity)
            fills.append(fill)
            self._book_position(order.symbol, order.side, fill.quantity, fill.price)
            status = OrderStatus.FILLED
        elif self._fill_mode == "partial":
            if fill_price is None:
                return Result.failure(  # type: ignore[return-value]
                    Error(code=ErrorCode.INVALID_DATA, msg=f"No price available for {order.symbol}", details=None)
                )
            first_ratio = self._partial_ratios[0]
            first_qty = order.quantity * first_ratio
            fill = self._make_fill(order, fill_price, first_qty)
            fills.append(fill)
            self._book_position(order.symbol, order.side, fill.quantity, fill.price)
            status = OrderStatus.FILLED if first_qty >= order.quantity else OrderStatus.PARTIALLY_FILLED

        submission = BrokerSubmission(
            broker_order_id=broker_id,
            status=status,
            fills=tuple(fills),
        )
        self._orders[order.client_order_id] = _BrokerOrderRecord(
            order=order,
            broker_order_id=broker_id,
            status=status,
            fills=fills,
            submission=submission,
        )
        return Result.successful(submission)

    def add_fill(self, client_order_id: uuid.UUID, quantity: Decimal, price: Decimal | None = None) -> Fill:
        '''Simulate a delayed or partial fill arriving later from the broker.'''
        record = self._orders[client_order_id]
        if record.status in {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED}:
            raise RuntimeError(f"Cannot fill terminal order in status {record.status}.")

        resolved_price = price if price is not None else self._resolve_fill_price(record.order)
        if resolved_price is None:
            raise ValueError(f"No fill price available for {record.order.symbol}.")

        fill = self._make_fill(record.order, resolved_price, quantity)
        record.fills.append(fill)
        self._book_position(record.order.symbol, record.order.side, fill.quantity, fill.price)

        total_filled = sum((f.quantity for f in record.fills), _ZERO)
        record.status = (
            OrderStatus.FILLED if total_filled >= record.order.quantity else OrderStatus.PARTIALLY_FILLED
        )
        return fill

    def cancel_order(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[OrderStatus]:
        record = self._orders.get(client_order_id)
        if record is None:
            return Result.failure(  # type: ignore[return-value]
                Error(code=ErrorCode.INVALID_DATA, msg=f"Unknown order {client_order_id}", details=None)
            )
        if record.status in {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED}:
            return Result.failure(  # type: ignore[return-value]
                Error(
                    code=ErrorCode.INVALID_DATA,
                    msg=f"Order {client_order_id} is already terminal ({record.status})",
                    details=None,
                )
            )
        record.status = OrderStatus.CANCELED
        return Result.successful(OrderStatus.CANCELED)

    def get_order_status(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[BrokerOrderUpdate]:
        record = self._orders.get(client_order_id)
        if record is None:
            return Result.failure(  # type: ignore[return-value]
                Error(code=ErrorCode.INVALID_DATA, msg=f"Unknown order {client_order_id}", details=None)
            )
        return Result.successful(
            BrokerOrderUpdate(
                client_order_id=client_order_id,
                broker_order_id=record.broker_order_id,
                status=record.status,
                fills=tuple(record.fills),
                reject_reason=record.reject_reason,
            )
        )

    def _resolve_fill_price(self, order: Order) -> Decimal | None:
        return self._prices.get(order.symbol, order.expected_price)

    def _make_fill(self, order: Order, price: Decimal, quantity: Decimal) -> Fill:
        fill_id = f"fill-{self._next_seq}"
        self._next_seq += 1
        return Fill(
            fill_id=fill_id,
            client_order_id=order.client_order_id,
            price=price,
            quantity=quantity,
            timestamp=self._clock().astimezone(timezone.utc),
        )

    def _book_position(self, symbol: str, side: OrderSide, quantity: Decimal, price: Decimal) -> None:
        signed_qty = quantity if side == OrderSide.BUY else -quantity
        self._positions[symbol] = self._positions.get(symbol, _ZERO) + signed_qty
        self._cash -= signed_qty * price
