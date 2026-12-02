'''
src/execution/ports.py

Ports (interfaces) separating execution orchestration from broker adapters.
'''
from dataclasses import dataclass
from typing import Protocol
import uuid

from src.core.results import Result
from src.execution.domain.enums import OrderStatus
from src.execution.domain.fill import Fill
from src.execution.domain.order import Order


@dataclass(frozen=True, slots=True, kw_only=True)
class BrokerSubmission:
    '''Result returned by a broker upon initial order submission.'''

    broker_order_id: str
    status: OrderStatus
    fills: tuple[Fill, ...] = ()
    reject_reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BrokerOrderUpdate:
    '''Snapshot of current broker-side order status and known executions.'''

    client_order_id: uuid.UUID
    broker_order_id: str | None
    status: OrderStatus
    fills: tuple[Fill, ...] = ()
    reject_reason: str | None = None


class BrokerPort(Protocol):
    '''Abstract interface implemented by every broker adapter.'''

    def submit_order(self, order: Order) -> Result[BrokerSubmission]:
        '''Submit an order idempotently to the broker.'''
        ...

    def cancel_order(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[OrderStatus]:
        '''Request cancellation of an open broker order.'''
        ...

    def get_order_status(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[BrokerOrderUpdate]:
        '''Query latest order status and executions from the broker.'''
        ...
