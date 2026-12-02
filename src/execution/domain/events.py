'''
src/execution/domain/events.py

Canonical domain events published by the Execution/OMS bounded context.
'''
from dataclasses import dataclass
from decimal import Decimal
import uuid

from src.core.base_event import BaseEvent
from src.execution.domain.enums import OrderSide, OrderType
from src.execution.domain.fill import Fill
from src.execution.domain.validation import (
    check_non_blank_str,
    check_non_negative_decimal,
    check_positive_decimal,
    check_uuid,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderSubmittedEvent(BaseEvent):
    '''Published when the broker acknowledges receipt of an order.'''

    client_order_id: uuid.UUID
    signal_id: uuid.UUID
    broker_order_id: str
    symbol: str
    side: OrderSide
    quantity: Decimal
    order_type: OrderType = OrderType.MARKET
    strategy_name: str

    def __post_init__(self) -> None:
        check_uuid(self.client_order_id, "client_order_id")
        check_uuid(self.signal_id, "signal_id")
        check_non_blank_str(self.broker_order_id, "broker_order_id")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        if not isinstance(self.side, OrderSide):
            raise TypeError(f"side must be OrderSide, got {type(self.side).__name__}.")
        if not isinstance(self.order_type, OrderType):
            raise TypeError(f"order_type must be OrderType, got {type(self.order_type).__name__}.")
        check_positive_decimal(self.quantity, "quantity")


@dataclass(frozen=True, slots=True, kw_only=True)
class FillEvent(BaseEvent):
    '''Published when an execution fill is recorded against an order.'''

    fill: Fill
    symbol: str
    side: OrderSide
    strategy_name: str
    commission: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if not isinstance(self.fill, Fill):
            raise TypeError(f"fill must be Fill, got {type(self.fill).__name__}.")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        if not isinstance(self.side, OrderSide):
            raise TypeError(f"side must be OrderSide, got {type(self.side).__name__}.")
        check_non_negative_decimal(self.commission, "commission")


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderRejectedEvent(BaseEvent):
    '''Published when an order is rejected by execution or the broker.'''

    client_order_id: uuid.UUID
    signal_id: uuid.UUID
    symbol: str
    side: OrderSide
    quantity: Decimal
    strategy_name: str
    reason: str

    def __post_init__(self) -> None:
        check_uuid(self.client_order_id, "client_order_id")
        check_uuid(self.signal_id, "signal_id")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        check_non_blank_str(self.reason, "reason")
        if not isinstance(self.side, OrderSide):
            raise TypeError(f"side must be OrderSide, got {type(self.side).__name__}.")
        check_positive_decimal(self.quantity, "quantity")


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderCanceledEvent(BaseEvent):
    '''Published when the broker confirms cancellation of an open order.'''

    client_order_id: uuid.UUID
    signal_id: uuid.UUID
    symbol: str
    side: OrderSide
    filled_quantity: Decimal
    remaining_quantity: Decimal
    strategy_name: str

    def __post_init__(self) -> None:
        check_uuid(self.client_order_id, "client_order_id")
        check_uuid(self.signal_id, "signal_id")
        check_non_blank_str(self.symbol, "symbol")
        check_non_blank_str(self.strategy_name, "strategy_name")
        if not isinstance(self.side, OrderSide):
            raise TypeError(f"side must be OrderSide, got {type(self.side).__name__}.")
        check_non_negative_decimal(self.filled_quantity, "filled_quantity")
        check_non_negative_decimal(self.remaining_quantity, "remaining_quantity")
