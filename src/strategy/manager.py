'''
src/strategy/manager.py
'''
from collections.abc import Sequence
import sys

from src.core.protocols import Subscribable
from src.core.router import EventRouter
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.strategy.base import Strategy
from src.strategy.domain.events import SignalEvent


class StrategyManager(Subscribable):
    '''Zone 2 adapter: routes MarketBarEvents to strategies and publishes SignalEvents.'''

    def __init__(self, strategies: Sequence[Strategy]) -> None:
        self._strategies = list(strategies)
        self._router: EventRouter | None = None
        self._errors: list[tuple[str, Exception]] = []

    @property
    def errors(self) -> tuple[tuple[str, Exception], ...]:
        return tuple(self._errors)

    def warmup(self, bars: Sequence[MarketBar]) -> None:
        for strategy in self._strategies:
            strategy.on_warmup(bars)

    def register_subscriptions(self, router: EventRouter) -> None:
        if self._router is router:
            return
        if self._router is not None:
            raise RuntimeError("StrategyManager is already registered with a different router.")
        self._router = router
        router.subscribe(MarketBarEvent, self.on_market_bar)

    def on_market_bar(self, event: MarketBarEvent) -> None:
        if self._router is None:
            return
        bar = event.bar
        for strategy in self._strategies:
            try:
                output = strategy.on_bar(bar)
            except Exception as exc:
                self._errors.append((strategy.strategy_id, exc))
                sys.stderr.write(f"Strategy {strategy.strategy_id} failed on bar {bar.symbol}: {exc}\n")
                continue
            if output is None:
                continue
            self._router.publish(
                SignalEvent(
                    symbol=output.symbol,
                    action=output.action,
                    units=output.units,
                    confidence=output.confidence,
                    strategy_name=output.strategy_name,
                    price=output.price,
                )
            )
