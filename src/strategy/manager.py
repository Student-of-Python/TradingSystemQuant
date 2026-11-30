'''
src/strategy/manager.py
'''
from collections.abc import Sequence
from datetime import datetime

from src.core.router import EventRouter
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.strategy.base import Strategy
from src.strategy.domain.events import SignalEvent


class StrategyManager:
    def __init__(self, strategies: Sequence[Strategy]) -> None:
        self._strategies = list(strategies)
        self._router: EventRouter | None = None

    def warmup(
        self,
        bars: Sequence[MarketBar],
        timestamps: Sequence[datetime],
    ) -> None:
        for strategy in self._strategies:
            strategy.on_warmup(bars, timestamps)

    def register_subscriptions(self, router: EventRouter) -> None:
        self._router = router
        router.subscribe(MarketBarEvent, self.on_market_bar)

    def on_market_bar(self, event: MarketBarEvent) -> None:
        if self._router is None:
            return

        bar = event.bar
        for strategy in self._strategies:
            if strategy.symbol != bar.symbol:
                continue
            try:
                signal = strategy.on_bar(bar, event.created_at)
            except Exception:
                continue
            if signal is None:
                continue
            self._router.publish(SignalEvent(signal=signal))
