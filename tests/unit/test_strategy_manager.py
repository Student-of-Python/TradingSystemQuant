from datetime import datetime, timezone
from decimal import Decimal
import unittest

from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent
from src.strategy.domain.value import StrategyOutput
from src.strategy.manager import StrategyManager
from src.strategy.sma_crossover import SmaCrossOverStrategy


def _bar(close: str = "100", symbol: str = "AAPL", day: int = 3) -> MarketBar:
    return MarketBar(
        symbol=symbol,
        timestamp=datetime(2026, 11, day, 14, 30, tzinfo=timezone.utc),
        resolution=TimeResolution.DAILY,
        open=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        volume=Decimal("1000"),
    )


class FakeStrategy:
    def __init__(self, output=None):
        self.output = output
        self.warmed = False
        self.seen_bars: list[MarketBar] = []

    @property
    def strategy_id(self) -> str:
        return "fake"

    def on_warmup(self, historical_bars) -> None:
        self.warmed = True

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        self.seen_bars.append(bar)
        return self.output


class StrategyManagerTest(unittest.TestCase):
    def test_publishes_signal_and_unwraps_market_bar(self):
        output = StrategyOutput(
            "AAPL",
            StrategyAction.BUY,
            Decimal("1"),
            Decimal("1"),
            "fake",
            Decimal("100"),
        )
        fake = FakeStrategy(output)
        manager = StrategyManager([fake])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        bar = _bar("100")
        router.publish(MarketBarEvent(bar=bar))
        router.drain()

        self.assertEqual(fake.seen_bars, [bar])
        self.assertEqual(len(published), 1)
        self.assertEqual(published[0].price, Decimal("100"))

    def test_none_publishes_nothing(self):
        manager = StrategyManager([FakeStrategy(None)])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        router.publish(MarketBarEvent(bar=_bar("100")))
        router.drain()

        self.assertEqual(published, [])

    def test_warmup_does_not_publish(self):
        strategy = FakeStrategy(
            StrategyOutput(
                "AAPL",
                StrategyAction.BUY,
                Decimal("1"),
                Decimal("1"),
                "fake",
                Decimal("100"),
            )
        )
        manager = StrategyManager([strategy])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        manager.warmup([_bar("100")])

        self.assertTrue(strategy.warmed)
        self.assertEqual(published, [])

    def test_sma_crossover_works_with_market_bar_event(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("5"))
        manager = StrategyManager([strategy])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)

        manager.warmup([_bar("10", day=1), _bar("10", day=2), _bar("10", day=3)])
        self.assertEqual(published, [])

        router.publish(MarketBarEvent(bar=_bar("13", day=4)))
        router.drain()

        self.assertEqual(len(published), 1)
        self.assertEqual(published[0].action, StrategyAction.BUY)
        self.assertEqual(published[0].units, Decimal("5"))
        self.assertEqual(published[0].price, Decimal("13"))


if __name__ == "__main__":
    unittest.main()
