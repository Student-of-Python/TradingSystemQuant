'''Mean reversion strategy unit tests. No network.'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.mean_reversion import MeanReversionStrategy

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def bar(close: str, day: int, symbol: str = "AAPL") -> MarketBar:
    price = Decimal(close)
    return MarketBar(
        symbol=symbol,
        timestamp=START + timedelta(days=day),
        resolution=TimeResolution.DAILY,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=Decimal("1"),
    )


class MeanReversionTest(unittest.TestCase):
    def test_buys_when_price_drops_below_mean(self):
        strategy = MeanReversionStrategy(
            "AAPL",
            period=3,
            entry_pct=Decimal("0.05"),
            exit_pct=Decimal("0"),
            units=Decimal("2"),
        )
        # Mean of 10,10,10 = 10; buy line = 9.5
        outs = [strategy.on_bar(bar("10", i)) for i in range(3)]
        self.assertTrue(all(o is None for o in outs))
        signal = strategy.on_bar(bar("9", 3))
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertEqual(signal.action, StrategyAction.BUY)
        self.assertEqual(signal.units, Decimal("2"))
        self.assertEqual(signal.price, Decimal("9"))

    def test_sells_when_price_returns_to_mean(self):
        strategy = MeanReversionStrategy(
            "AAPL",
            period=3,
            entry_pct=Decimal("0.05"),
            exit_pct=Decimal("0"),
        )
        for i in range(3):
            strategy.on_bar(bar("10", i))
        self.assertIsNotNone(strategy.on_bar(bar("9", 3)))
        # After buy, closes are 10,10,9 mean~9.67; then 10 is above mean -> sell
        signal = strategy.on_bar(bar("10", 4))
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertEqual(signal.action, StrategyAction.SELL)

    def test_no_second_buy_while_in_position(self):
        strategy = MeanReversionStrategy(
            "AAPL",
            period=3,
            entry_pct=Decimal("0.05"),
            exit_pct=Decimal("0"),
        )
        for i in range(3):
            strategy.on_bar(bar("10", i))
        self.assertIsNotNone(strategy.on_bar(bar("9", 3)))
        self.assertIsNone(strategy.on_bar(bar("8", 4)))


if __name__ == "__main__":
    unittest.main()
