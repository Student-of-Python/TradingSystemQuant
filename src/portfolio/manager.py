'''
src/portfolio/manager.py
'''
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from src.core.base_event import BaseEvent
from src.core.protocols import Subscribable
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.router import EventRouter
from src.portfolio.domain.events import PortfolioUpdatedEvent
from src.portfolio.domain.ledger import Portfolio
from src.portfolio.domain.value import FillNotice, FillSide


def _resolve_default_bar_event_type() -> type[BaseEvent]:
    from src.data.domain.events import MarketBarEvent

    return MarketBarEvent


def _resolve_default_fill_event_type() -> type[BaseEvent] | None:
    try:
        from src.execution.domain.events import FillEvent
    except ImportError:
        return None
    if isinstance(FillEvent, type) and issubclass(FillEvent, BaseEvent):
        return FillEvent
    return None


def _to_decimal(value: Any, field_name: str = "value") -> Decimal:
    if isinstance(value, bool):
        raise InitializationInvalidDataValue(f"{field_name} cannot be a bool.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise InitializationInvalidDataValue(f"{field_name} must be numeric, got {value!r}") from None
    if not dec.is_finite():
        raise InitializationInvalidDataValue(f"{field_name} must be finite, got {value!r}")
    return dec


class PortfolioManager(Subscribable):
    '''Subscribes to fill and market bar events to keep virtual strategy ledgers updated.'''

    def __init__(
        self,
        portfolio: Portfolio,
        *,
        bar_event_type: type[BaseEvent] | None = None,
        fill_event_type: type[BaseEvent] | None = None,
        default_strategy_name: str | None = None,
        emit_updates: bool = False,
    ) -> None:
        self._portfolio = portfolio
        self._bar_event_type = (
            bar_event_type if bar_event_type is not None else _resolve_default_bar_event_type()
        )
        self._fill_event_type = (
            fill_event_type if fill_event_type is not None else _resolve_default_fill_event_type()
        )
        self._default_strategy_name = default_strategy_name
        self._emit_updates = emit_updates
        self._router: EventRouter | None = None

    @property
    def portfolio(self) -> Portfolio:
        return self._portfolio

    def register_subscriptions(self, router: EventRouter) -> None:
        if self._router is router:
            return
        if self._router is not None:
            raise RuntimeError("PortfolioManager is already registered with a different router.")
        if self._fill_event_type is None:
            raise RuntimeError("fill_event_type must be provided until Execution FillEvent is available.")
        self._router = router
        router.subscribe(self._bar_event_type, self.on_market_bar)
        router.subscribe(self._fill_event_type, self.on_fill)

    def on_market_bar(self, event: BaseEvent) -> None:
        bar = getattr(event, "bar", event)
        symbol = getattr(bar, "symbol", None)
        if not isinstance(symbol, str) or not symbol.strip():
            raise InitializationInvalidDataValue("Bar event is missing a valid 'symbol'.")
        close_price = _to_decimal(getattr(bar, "close", None), "close")
        self._portfolio.mark_to_market(symbol, close_price)

    def on_fill(self, event: BaseEvent) -> bool:
        notice = self._extract_fill_notice(event)
        applied = self._portfolio.apply_fill(notice)
        if applied and self._emit_updates and self._router is not None:
            self._router.publish(
                PortfolioUpdatedEvent(
                    fill_id=notice.fill_id,
                    symbol=notice.symbol,
                    side=notice.side,
                    quantity=notice.quantity,
                    price=notice.price,
                    strategy_name=notice.strategy_name,
                    strategy_cash=self._portfolio.strategy_cash(notice.strategy_name),
                    strategy_quantity=self._portfolio.strategy_quantity(
                        notice.strategy_name, notice.symbol
                    ),
                    net_quantity=self._portfolio.net_quantity(notice.symbol),
                )
            )
        return applied

    def _extract_fill_notice(self, event: Any) -> FillNotice:
        fill_obj = getattr(event, "fill", event)
        raw_side = getattr(event, "side", getattr(fill_obj, "side", None))
        if raw_side is None:
            raise ValueError("Fill event is missing 'side'.")
        side_value = raw_side.value if isinstance(raw_side, Enum) else raw_side
        try:
            side = FillSide(str(side_value))
        except ValueError:
            raise InitializationInvalidDataValue(f"Unsupported fill side: {side_value!r}") from None

        raw_symbol = getattr(event, "symbol", getattr(fill_obj, "symbol", None))
        if not raw_symbol:
            raise ValueError("Fill event is missing 'symbol'.")

        strategy_name = getattr(event, "strategy_name", None) or self._default_strategy_name
        if not strategy_name:
            raise ValueError("Fill event is missing 'strategy_name'.")

        raw_fill_id = getattr(fill_obj, "fill_id", None)
        if raw_fill_id is None:
            raise ValueError("Fill event is missing 'fill_id'.")

        raw_commission = getattr(event, "commission", getattr(fill_obj, "commission", Decimal("0")))
        return FillNotice(
            fill_id=str(raw_fill_id),
            symbol=str(raw_symbol),
            side=side,
            quantity=_to_decimal(getattr(fill_obj, "quantity", None), "quantity"),
            price=_to_decimal(getattr(fill_obj, "price", None), "price"),
            timestamp=getattr(fill_obj, "timestamp", None),
            strategy_name=strategy_name,
            commission=_to_decimal(raw_commission, "commission"),
        )
