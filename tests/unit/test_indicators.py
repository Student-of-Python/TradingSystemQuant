from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from src.strategy.indicators import OutOfOrderBarError, SimpleMovingAverage

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(day: int) -> datetime:
    return START + timedelta(days=day)


class SimpleMovingAverageTest(unittest.TestCase):
    def test_not_ready_until_period(self):
        sma = SimpleMovingAverage(3)
        self.assertFalse(sma.is_ready)
        self.assertIsNone(sma.update(at(0), Decimal("10")))
        self.assertIsNone(sma.update(at(1), Decimal("20")))
        self.assertFalse(sma.is_ready)
        self.assertIsNone(sma.value)
        self.assertEqual(sma.update(at(2), Decimal("30")), Decimal("20"))
        self.assertTrue(sma.is_ready)

    def test_rolls_window(self):
        sma = SimpleMovingAverage(2)
        sma.update(at(0), Decimal("10"))
        sma.update(at(1), Decimal("20"))
        self.assertEqual(sma.update(at(2), Decimal("40")), Decimal("30"))
        self.assertEqual(sma.value, Decimal("30"))

    def test_rejects_equal_timestamp(self):
        sma = SimpleMovingAverage(2)
        sma.update(at(0), Decimal("10"))
        sma.update(at(1), Decimal("20"))
        with self.assertRaises(OutOfOrderBarError):
            sma.update(at(1), Decimal("99"))
        self.assertEqual(sma.value, Decimal("15"))

    def test_rejects_older_timestamp_without_changing_state(self):
        sma = SimpleMovingAverage(2)
        sma.update(at(5), Decimal("10"))
        with self.assertRaises(OutOfOrderBarError):
            sma.update(at(4), Decimal("99"))
        self.assertFalse(sma.is_ready)
        self.assertEqual(sma.update(at(6), Decimal("20")), Decimal("15"))

    def test_rejects_naive_timestamp(self):
        sma = SimpleMovingAverage(2)
        with self.assertRaises(ValueError):
            sma.update(datetime(2026, 1, 1), Decimal("10"))
        self.assertIsNone(sma.last_timestamp)

    def test_invalid_period(self):
        with self.assertRaises(ValueError):
            SimpleMovingAverage(0)


if __name__ == "__main__":
    unittest.main()
