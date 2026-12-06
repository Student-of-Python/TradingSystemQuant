'''Replay fills at the bar's close and timestamp. No network.'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.replay import FakeReplaySession, replay_bars
from src.strategy.sma_crossover import SmaCrossOverStrategy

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


class ReplayTest(unittest.TestCase):
    def test_fill_uses_bar_close_and_timestamp(self):
        bars = [bar("10", i) for i in range(3)] + [bar("13", 3)]
        rows = replay_bars(bars, short_window=2, long_window=3, units=Decimal("1"))

        self.assertEqual(len(rows), 4)
        self.assertIsNone(rows[0]["fill"])
        self.assertIsNone(rows[1]["fill"])
        self.assertIsNone(rows[2]["fill"])

        fill = rows[3]["fill"]
        self.assertIsNotNone(fill)
        self.assertEqual(fill["side"], "BUY")
        self.assertEqual(fill["price"], "13")
        self.assertEqual(fill["timestamp"], bars[3].timestamp.isoformat())
        self.assertEqual(fill["quantity"], "1")

    def test_flat_bar_has_no_fill(self):
        bars = [bar("10", i) for i in range(3)] + [bar("10", 3)]
        rows = replay_bars(bars, short_window=2, long_window=3)
        self.assertIsNone(rows[3]["fill"])
        self.assertEqual(rows[3]["close"], "10")
        self.assertEqual(rows[3]["volume"], "1")
        self.assertIn("open", rows[3])
        self.assertIn("high", rows[3])
        self.assertIn("low", rows[3])

    def test_session_process_bar_sets_price(self):
        strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("1"))
        session = FakeReplaySession(strategy)
        try:
            last = None
            for b in [bar("10", i) for i in range(3)] + [bar("13", 3)]:
                last = session.process_bar(b)
            assert last is not None
            self.assertIsNotNone(last["fill"])
            self.assertEqual(last["fill"]["price"], "13")
            self.assertEqual(last["fill"]["strategy"], strategy.strategy_id)
        finally:
            session.stop()


if __name__ == "__main__":
    unittest.main()
