'''
src/execution/adapters/alpaca_broker.py

Anti-corruption adapter for Alpaca Trading API implementing BrokerPort.
alpaca-py is imported lazily so unit tests run without the SDK installed.
'''
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from src.core.results import Error, ErrorCode, Result
from src.execution.domain.enums import OrderSide, OrderStatus
from src.execution.domain.fill import Fill
from src.execution.domain.order import Order
from src.execution.ports import BrokerOrderUpdate, BrokerSubmission


def _map_alpaca_status(raw_status: Any) -> OrderStatus:
    text = str(getattr(raw_status, "value", raw_status)).lower()
    mapping = {
        "new": OrderStatus.SUBMITTED,
        "accepted": OrderStatus.SUBMITTED,
        "pending_new": OrderStatus.SUBMITTED,
        "partially_filled": OrderStatus.PARTIALLY_FILLED,
        "filled": OrderStatus.FILLED,
        "canceled": OrderStatus.CANCELED,
        "expired": OrderStatus.CANCELED,
        "rejected": OrderStatus.REJECTED,
    }
    return mapping.get(text, OrderStatus.SUBMITTED)


def _extract_fills(raw_order: Any, client_order_id: uuid.UUID, status: OrderStatus) -> tuple[Fill, ...]:
    filled_qty_raw = getattr(raw_order, "filled_qty", None)
    filled_avg_raw = getattr(raw_order, "filled_avg_price", None)
    if not filled_qty_raw or not filled_avg_raw:
        return ()

    filled_qty = Decimal(str(filled_qty_raw))
    filled_avg = Decimal(str(filled_avg_raw))
    if filled_qty <= 0 or filled_avg <= 0:
        return ()

    raw_ts = getattr(raw_order, "filled_at", None) or getattr(raw_order, "updated_at", None)
    if isinstance(raw_ts, datetime) and raw_ts.tzinfo is not None:
        ts = raw_ts.astimezone(timezone.utc)
    else:
        ts = datetime.now(timezone.utc)

    broker_id = str(getattr(raw_order, "id", client_order_id))
    fill_id = f"{broker_id}:{status.value}:{filled_qty}"
    return (
        Fill(
            fill_id=fill_id,
            client_order_id=client_order_id,
            price=filled_avg,
            quantity=filled_qty,
            timestamp=ts,
        ),
    )


class AlpacaBrokerAdapter:
    '''Alpaca Paper/Live Trading adapter implementing BrokerPort.'''

    def __init__(
        self,
        api_key: str,
        secret_key: str,
        *,
        paper: bool = True,
        client: Any | None = None,
    ) -> None:
        if client is None:
            from alpaca.trading.client import TradingClient

            client = TradingClient(api_key, secret_key, paper=paper)
        self._client = client

    def submit_order(self, order: Order) -> Result[BrokerSubmission]:
        try:
            from alpaca.trading.enums import OrderSide as AlpacaSide, TimeInForce
            from alpaca.trading.requests import MarketOrderRequest

            alpaca_side = AlpacaSide.BUY if order.side == OrderSide.BUY else AlpacaSide.SELL
            request = MarketOrderRequest(
                symbol=order.symbol,
                qty=float(order.quantity),
                side=alpaca_side,
                time_in_force=TimeInForce.DAY,
                client_order_id=str(order.client_order_id),
            )
            raw = self._client.submit_order(order_data=request)
            status = _map_alpaca_status(getattr(raw, "status", "accepted"))
            broker_id = str(getattr(raw, "id", ""))
            fills = _extract_fills(raw, order.client_order_id, status)
            return Result.successful(
                BrokerSubmission(
                    broker_order_id=broker_id,
                    status=status,
                    fills=fills,
                )
            )
        except Exception as exc:
            return Result.failure(  # type: ignore[return-value]
                Error.connection_failed(f"Alpaca submit_order failed: {exc}", {"client_order_id": str(order.client_order_id)})
            )

    def cancel_order(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[OrderStatus]:
        target_id = broker_order_id or str(client_order_id)
        try:
            self._client.cancel_order_by_id(target_id)
            return Result.successful(OrderStatus.CANCELED)
        except Exception as exc:
            return Result.failure(  # type: ignore[return-value]
                Error(code=ErrorCode.CONNECTION_FAILURE, msg=f"Alpaca cancel failed: {exc}", details=None)
            )

    def get_order_status(
        self,
        client_order_id: uuid.UUID,
        broker_order_id: str | None = None,
    ) -> Result[BrokerOrderUpdate]:
        try:
            if broker_order_id:
                raw = self._client.get_order_by_id(broker_order_id)
            else:
                raw = self._client.get_order_by_client_id(str(client_order_id))
            status = _map_alpaca_status(getattr(raw, "status", "accepted"))
            resolved_broker_id = str(getattr(raw, "id", broker_order_id or "")) or None
            fills = _extract_fills(raw, client_order_id, status)
            return Result.successful(
                BrokerOrderUpdate(
                    client_order_id=client_order_id,
                    broker_order_id=resolved_broker_id,
                    status=status,
                    fills=fills,
                )
            )
        except Exception as exc:
            return Result.failure(  # type: ignore[return-value]
                Error.connection_failed(f"Alpaca get_order_status failed: {exc}", {"client_order_id": str(client_order_id)})
            )
