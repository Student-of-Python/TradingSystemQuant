from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.sma_crossover import SmaCrossOverStrategy

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def feed(symbol: str, closes: list[str], offset: int = 0):
    '''Returns (bars, timestamps) with strictly increasing daily timestamps.'''
    bars = [MarketBar(symbol, Decimal(c)) for c in closes]
    stamps = [START + timedelta(days=offset + i) for i in range(len(closes))]
    return bars, stamps


def one(symbol: str, close: str, day: int):
    bars, stamps = feed(symbol, [close], offset=day)
    return bars[0], stamps[0]


class SmaCrossoverTest(unittest.TestCase):
    def test_no_signal_before_warmup(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        bar, ts = one("AAPL", "10", 0)
        self.assertIsNone(strategy.on_bar(bar, ts))

    def test_cross_up_buys(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        strategy.on_warmup(*feed("AAPL", ["10", "10", "10"]))
        out = strategy.on_bar(*one("AAPL", "13", 3))
        self.assertIsNotNone(out)
        self.assertEqual(out.action, StrategyAction.BUY)
        self.assertEqual(out.price, Decimal("13"))

    def test_cross_down_sells(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        strategy.on_warmup(*feed("AAPL", ["10", "10", "10"]))
        out = strategy.on_bar(*one("AAPL", "7", 3))
        self.assertIsNotNone(out)
        self.assertEqual(out.action, StrategyAction.SELL)

    def test_no_cross_returns_none(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        strategy.on_warmup(*feed("AAPL", ["10", "10", "10"]))
        self.assertIsNone(strategy.on_bar(*one("AAPL", "10", 3)))

    def test_other_symbol_is_ignored(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        strategy.on_warmup(*feed("AAPL", ["10", "10", "10"]))
        self.assertIsNone(strategy.on_bar(*one("MSFT", "100", 3)))
        # The ignored bar must not have reached the indicators.
        out = strategy.on_bar(*one("AAPL", "13", 3))
        self.assertIsNotNone(out)
        self.assertEqual(out.action, StrategyAction.BUY)

    def test_warmup_rejects_mismatched_lengths(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3)
        bars, _ = feed("AAPL", ["10", "10"])
        with self.assertRaises(ValueError):
            strategy.on_warmup(bars, [START])


if __name__ == "__main__":
    unittest.main()
