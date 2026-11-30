from decimal import Decimal
import unittest

from src.core.router import EventRouter
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent
from src.strategy.domain.value import Signal
from src.strategy.manager import StrategyManager


class FakeStrategy:
    def __init__(self, symbol: str = "AAPL", output=None, fail: bool = False):
        self._symbol = symbol
        self.output = output
        self.fail = fail
        self.warmed = False
        self.seen = 0

    @property
    def strategy_id(self) -> str:
        return "fake"

    @property
    def symbol(self) -> str:
        return self._symbol

    def on_warmup(self, historical_bars, timestamps) -> None:
        self.warmed = True

    def on_bar(self, bar, timestamp) -> Signal | None:
        self.seen += 1
        if self.fail:
            raise RuntimeError("boom")
        return self.output


class StrategyManagerTest(unittest.TestCase):
    def test_publishes_signal(self):
        signal = Signal(
            "AAPL",
            StrategyAction.BUY,
            Decimal("1"),
            Decimal("1"),
            "fake",
            Decimal("100"),
        )
        manager = StrategyManager([FakeStrategy(output=signal)])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        router.publish(MarketBarEvent(bar=MarketBar("AAPL", Decimal("100"))))
        router.dispatch_next()
        router.dispatch_next()

        self.assertEqual(len(published), 1)
        self.assertEqual(published[0].signal.price, Decimal("100"))

    def test_none_publishes_nothing(self):
        manager = StrategyManager([FakeStrategy(output=None)])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        router.publish(MarketBarEvent(bar=MarketBar("AAPL", Decimal("100"))))
        router.dispatch_next()

        self.assertEqual(published, [])

    def test_warmup_does_not_publish(self):
        strategy = FakeStrategy(
            output=Signal(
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
        manager.warmup([], [])

        self.assertTrue(strategy.warmed)
        self.assertEqual(published, [])

    def test_skips_other_symbol(self):
        strategy = FakeStrategy(symbol="AAPL", output=None)
        manager = StrategyManager([strategy])
        router = EventRouter()
        manager.register_subscriptions(router)
        router.publish(MarketBarEvent(bar=MarketBar("MSFT", Decimal("100"))))
        router.dispatch_next()
        self.assertEqual(strategy.seen, 0)

    def test_one_failure_does_not_block_others(self):
        good = Signal(
            "AAPL",
            StrategyAction.BUY,
            Decimal("1"),
            Decimal("1"),
            "good",
            Decimal("100"),
        )
        manager = StrategyManager([
            FakeStrategy(symbol="AAPL", fail=True),
            FakeStrategy(symbol="AAPL", output=good),
        ])
        router = EventRouter()
        manager.register_subscriptions(router)

        published = []
        router.subscribe(SignalEvent, published.append)
        router.publish(MarketBarEvent(bar=MarketBar("AAPL", Decimal("100"))))
        router.dispatch_next()
        router.dispatch_next()

        self.assertEqual(len(published), 1)
        self.assertEqual(published[0].signal.strategy_name, "good")


if __name__ == "__main__":
    unittest.main()
