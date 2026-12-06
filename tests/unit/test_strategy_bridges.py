'''Bridge adapters for external strategies. No network / no torch.'''
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from pathlib import Path

import pandas as pd

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.strategy.bridges.lstm_pcs import LstmPutCreditSpreadStrategy
from src.strategy.bridges.marl import MarlMetaStrategy, load_marl_blended_weights
from src.strategy.domain.enums import StrategyAction

START = datetime(2020, 1, 6, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[2]
MARL_RESULTS = ROOT / "external" / "MARL_strategy" / "results"


def bar(symbol: str, close: str, day: int) -> MarketBar:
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


@unittest.skipUnless(MARL_RESULTS.exists(), "MARL_strategy results not vendored")
class MarlBridgeTest(unittest.TestCase):
    def test_loads_blended_weights(self):
        weights = load_marl_blended_weights("AAPL")
        self.assertGreater(len(weights), 100)
        self.assertTrue((weights >= 0).all())

    def test_emits_buy_when_weight_high(self):
        idx = pd.date_range("2020-01-06", periods=5, tz="UTC")
        weights = pd.Series([0.01, 0.01, 0.06, 0.06, 0.01], index=idx)
        strategy = MarlMetaStrategy("AAPL", units=Decimal("10"), entry_weight=0.04, exit_weight=0.02, weights=weights)
        outs = [strategy.on_bar(bar("AAPL", "100", i)) for i in range(5)]
        self.assertIsNone(outs[0])
        self.assertIsNone(outs[1])
        self.assertIsNotNone(outs[2])
        assert outs[2] is not None
        self.assertEqual(outs[2].action, StrategyAction.BUY)
        self.assertIsNotNone(outs[4])
        assert outs[4] is not None
        self.assertEqual(outs[4].action, StrategyAction.SELL)


class LstmBridgeTest(unittest.TestCase):
    def test_runs_without_keras_uses_volume(self):
        strategy = LstmPutCreditSpreadStrategy("SPY", units=Decimal("5"), use_keras=False, buffer_size=80)
        closes = [100 + (i % 7) * 0.5 for i in range(200)]
        bars = []
        for i, c in enumerate(closes):
            b = bar("SPY", str(round(c, 2)), i)
            # Vary volume so Volume Ratio feature is non-trivial.
            bars.append(
                MarketBar(
                    symbol=b.symbol,
                    timestamp=b.timestamp,
                    resolution=b.resolution,
                    open=b.open,
                    high=b.high,
                    low=b.low,
                    close=b.close,
                    volume=Decimal(str(1000 + (i % 20) * 50)),
                )
            )
        strategy.on_warmup(bars[:120])
        emitted = 0
        for b in bars[120:]:
            if strategy.on_bar(b) is not None:
                emitted += 1
        self.assertGreaterEqual(emitted, 0)  # may or may not trade; must not crash
        self.assertEqual(strategy.strategy_id, "lstm_pcs_spy")
        self.assertEqual(len(strategy._volumes), len(strategy._closes))


if __name__ == "__main__":
    unittest.main()
