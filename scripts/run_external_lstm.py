'''
Run the linked lstm-put-credit-spread bridge (no QuantConnect required).

Builds the standalone LSTM feature path on synthetic/demo bars and prints
whether the strategy would enter/exit a put-credit-spread proxy.

Usage:
  PYTHONPATH=. python scripts/run_external_lstm.py
'''
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from src.data.domain.enums import TimeResolution
    from src.data.domain.value import MarketBar
    from src.strategy.bridges.lstm_pcs import LstmPutCreditSpreadStrategy

    strategy = LstmPutCreditSpreadStrategy("SPY", units=Decimal("50"), use_keras=False)
    start = datetime(2024, 1, 2, tzinfo=timezone.utc)
    # Synthetic rising-then-falling vol path so the rule fallback fires.
    closes = [100 + i * 0.1 for i in range(120)] + [112 - i * 0.4 for i in range(80)]
    bars = []
    for i, close in enumerate(closes):
        price = Decimal(str(round(close, 4)))
        bars.append(
            MarketBar(
                symbol="SPY",
                timestamp=start + timedelta(hours=i),
                resolution=TimeResolution.HOURLY,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=Decimal("1"),
            )
        )

    strategy.on_warmup(bars[:150])
    signals = []
    for bar in bars[150:]:
        out = strategy.on_bar(bar)
        if out is not None:
            signals.append((bar.timestamp.isoformat(), out.action.value, str(out.price)))

    print(f"LSTM PCS root: {ROOT / 'external' / 'lstm-put-credit-spread'}")
    print(f"strategy_id: {strategy.strategy_id}")
    print(f"warmup bars: 150  live bars: {len(bars) - 150}")
    print(f"signals emitted: {len(signals)}")
    for row in signals[:10]:
        print(" ", row)
    if len(signals) > 10:
        print(f"  … {len(signals) - 10} more")
    print("Bridge OK (rule fallback; install tensorflow for full Keras LSTM).")
    print("Full options path still runs in QuantConnect via external/.../main.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
