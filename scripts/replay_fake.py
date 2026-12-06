'''
Fetch 1 year of hourly AAPL bars from Alpaca and replay SMA crossover +
mean reversion on FakeBroker via TradingPipeline. Writes dashboard logs + meta.json.

Requires ALPACA_API_KEY and ALPACA_SECRET_KEY (from .env or the environment).

Usage:
  PYTHONPATH=. python scripts/replay_fake.py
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
from src.strategy.mean_reversion import MeanReversionStrategy
from src.strategy.sma_crossover import SmaCrossOverStrategy

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
DASHBOARD = ROOT / "dashboard"
META_PATH = DASHBOARD / "meta.json"
SMA_LOG = DASHBOARD / "sma_replay_log.jsonl"
MR_LOG = DASHBOARD / "mean_reversion_replay_log.jsonl"
LEGACY_LOG = DASHBOARD / "replay_log.jsonl"

SYMBOL = "AAPL"
LOOKBACK_DAYS = 365  # 1 year OHLCV
TIMEFRAME = TimeResolution.HOURLY
STARTING_CASH = Decimal("100000")
UNITS = Decimal("50")

SMA_SHORT = 5
SMA_LONG = 20
MR_PERIOD = 20
MR_ENTRY_PCT = Decimal("0.01")
MR_EXIT_PCT = Decimal("0")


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
        raise SystemExit("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set (or present in .env).")

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=LOOKBACK_DAYS)
    feed = AlpacaDataFeed(key, secret)
    bars = list(feed.get_historical_bars(SYMBOL, start, end, TIMEFRAME))
    if not bars:
        raise SystemExit("Alpaca returned no hourly bars for the window.")

    sma = SmaCrossOverStrategy(SYMBOL, short_window=SMA_SHORT, long_window=SMA_LONG, units=UNITS)
    mr = MeanReversionStrategy(
        SYMBOL,
        period=MR_PERIOD,
        entry_pct=MR_ENTRY_PCT,
        exit_pct=MR_EXIT_PCT,
        units=UNITS,
    )

    sma_rows = replay_bars(bars, sma, starting_cash=STARTING_CASH, log_path=SMA_LOG)
    mr_rows = replay_bars(bars, mr, starting_cash=STARTING_CASH, log_path=MR_LOG)
    LEGACY_LOG.write_text(SMA_LOG.read_text(encoding="utf-8"), encoding="utf-8")

    sma_fills = sum(1 for row in sma_rows if row.get("fill") is not None)
    mr_fills = sum(1 for row in mr_rows if row.get("fill") is not None)
    meta = {
        "symbol": SYMBOL,
        "timeframe": TIMEFRAME.value,
        "lookback_days": LOOKBACK_DAYS,
        "starting_cash": str(STARTING_CASH),
        "units": str(UNITS),
        "bars": len(bars),
        "first_bar": bars[0].timestamp.isoformat(),
        "last_bar": bars[-1].timestamp.isoformat(),
        "live": False,
        "strategies": {
            "sma_crossover": {
                "id": sma.strategy_id,
                "short_window": SMA_SHORT,
                "long_window": SMA_LONG,
                "units": str(UNITS),
                "log": SMA_LOG.name,
                "fills": sma_fills,
            },
            "mean_reversion": {
                "id": mr.strategy_id,
                "period": MR_PERIOD,
                "entry_pct": str(MR_ENTRY_PCT),
                "exit_pct": str(MR_EXIT_PCT),
                "units": str(UNITS),
                "log": MR_LOG.name,
                "fills": mr_fills,
            },
        },
    }
    META_PATH.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {len(bars)} {TIMEFRAME.value} bars · {UNITS} shares/signal | "
        f"SMA fills={sma_fills} | mean-reversion fills={mr_fills}"
    )


if __name__ == "__main__":
    main()
