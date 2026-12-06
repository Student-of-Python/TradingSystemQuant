'''
Replay AAPL bars through local + linked strategies on FakeBroker.

Strategies:
  - SMA crossover (built-in)
  - Mean reversion (built-in)
  - MARL meta bridge (external/MARL_strategy weights)
  - LSTM put-credit-spread bridge (vol proxy on AAPL)

Writes dashboard/linked_*.jsonl and updates meta.json strategies section.

Usage:
  PYTHONPATH=. python scripts/run_linked_strategies.py
'''
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from src.data.adapters.alpaca import AlpacaDataFeed
from src.data.domain.enums import TimeResolution
from src.replay import replay_bars
from src.strategy.bridges.lstm_pcs import LstmPutCreditSpreadStrategy
from src.strategy.bridges.marl import MarlMetaStrategy
from src.strategy.mean_reversion import MeanReversionStrategy
from src.strategy.sma_crossover import SmaCrossOverStrategy

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
DASHBOARD = ROOT / "dashboard"
META_PATH = DASHBOARD / "meta.json"

SYMBOL = "AAPL"
LOOKBACK_DAYS = 365  # 1 year OHLCV
TIMEFRAME = TimeResolution.HOURLY
UNITS = Decimal("50")
CASH = Decimal("100000")


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    env.update(os.environ)
    return env


def main() -> None:
    env = load_env()
    key = env.get("ALPACA_API_KEY")
    secret = env.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("ALPACA_API_KEY and ALPACA_SECRET_KEY required in .env")

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=LOOKBACK_DAYS)
    bars = list(AlpacaDataFeed(key, secret).get_historical_bars(SYMBOL, start, end, TIMEFRAME))
    if not bars:
        raise SystemExit("no bars returned")

    # Dashboard expects these hourly filenames for 1M–MAX ranges.
    log_names = {
        "sma_crossover": "sma_replay_log.jsonl",
        "mean_reversion": "mean_reversion_replay_log.jsonl",
        "marl_meta": "linked_marl_meta.jsonl",
        "lstm_pcs": "linked_lstm_pcs.jsonl",
    }
    strategies = {
        "sma_crossover": SmaCrossOverStrategy(SYMBOL, short_window=5, long_window=20, units=UNITS),
        "mean_reversion": MeanReversionStrategy(SYMBOL, period=20, entry_pct=Decimal("0.01"), units=UNITS),
        "marl_meta": MarlMetaStrategy(SYMBOL, units=UNITS),
        "lstm_pcs": LstmPutCreditSpreadStrategy(SYMBOL, units=UNITS, use_keras=False),
    }

    meta_strategies = {}
    for key_name, strategy in strategies.items():
        log_path = DASHBOARD / log_names[key_name]
        rows = replay_bars(bars, strategy, starting_cash=CASH, log_path=log_path)
        fills = sum(1 for r in rows if r.get("fill") is not None)
        entry = {
            "id": strategy.strategy_id,
            "log": log_path.name,
            "fills": fills,
            "units": str(UNITS),
            "source": {
                "sma_crossover": "built-in",
                "mean_reversion": "built-in",
                "marl_meta": "external/MARL_strategy",
                "lstm_pcs": "external/lstm-put-credit-spread",
            }[key_name],
        }
        if key_name == "sma_crossover":
            entry.update({"short_window": 5, "long_window": 20})
        if key_name == "mean_reversion":
            entry.update({"period": 20, "entry_pct": "0.01", "exit_pct": "0"})
        meta_strategies[key_name] = entry
        print(f"{key_name}: fills={fills} → {log_path.name}")

    meta = {
        "symbol": SYMBOL,
        "timeframe": TIMEFRAME.value,
        "lookback_days": LOOKBACK_DAYS,
        "starting_cash": str(CASH),
        "units": str(UNITS),
        "bars": len(bars),
        "first_bar": bars[0].timestamp.isoformat(),
        "last_bar": bars[-1].timestamp.isoformat(),
        "live": False,
        "linked": True,
        "strategies": meta_strategies,
    }
    META_PATH.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote meta → {META_PATH}")


if __name__ == "__main__":
    main()
