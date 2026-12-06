'''Put credit spread accounting. No network.'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.options.put_spread import occ_put, replay_put_credit_spreads

START = datetime(2026, 1, 5, 20, tzinfo=timezone.utc)


def bar(close: str, day: int) -> MarketBar:
    price = Decimal(close)
    return MarketBar(
        symbol="AAPL",
        timestamp=START + timedelta(days=day),
        resolution=TimeResolution.DAILY,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=Decimal("1"),
    )


class PutSpreadTest(unittest.TestCase):
    def test_occ_symbol(self):
        self.assertEqual(occ_put("AAPL", datetime(2026, 12, 18).date(), 330), "AAPL261218P00330000")

    def test_credit_spread_books_premium(self):
        def quote(symbol: str, day):
            strike = int(symbol[-8:]) / 1000
            early = day <= datetime(2026, 1, 6).date()
            if strike >= 320:
                return 4.0 if early else 1.0
            return 1.0 if early else 0.4

        bars = [bar("340", i) for i in range(3)]
        want_days = {bars[0].timestamp.date(), bars[1].timestamp.date()}

        rows = replay_put_credit_spreads(
            bars,
            quote,
            budget=Decimal("80000"),
            want_spread=lambda b: b.timestamp.date() in want_days,
            strike_step=10,
            starting_cash=Decimal("100000"),
        )
        self.assertEqual(len(rows), 3)
        self.assertIsNotNone(rows[0]["fill"])
        self.assertEqual(rows[0]["fill"]["side"], "SELL")
        self.assertIn("book_equity", rows[-1])
        # After the signal drops on day 3 the spread is closed and P&L is realized.
        self.assertEqual(rows[2]["fill"]["side"], "BUY")
        self.assertGreater(Decimal(rows[2]["book_equity"]), Decimal("100000"))


if __name__ == "__main__":
    unittest.main()
