from decimal import Decimal
import unittest

from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent
from src.strategy.domain.value import Signal


class SignalTest(unittest.TestCase):
    def test_signal_event_wraps_signal(self):
        signal = Signal(
            "AAPL",
            StrategyAction.BUY,
            Decimal("10"),
            Decimal("0.8"),
            "momentum",
            Decimal("150.25"),
        )
        event = SignalEvent(signal=signal)
        self.assertEqual(event.signal.price, Decimal("150.25"))

    def test_signal_is_frozen(self):
        signal = Signal(
            "AAPL",
            StrategyAction.SELL,
            Decimal("2"),
            Decimal("0.4"),
            "momentum",
            Decimal("100"),
        )
        with self.assertRaises(AttributeError):
            signal.action = StrategyAction.BUY


if __name__ == "__main__":
    unittest.main()
