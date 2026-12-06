'''
Replay the LSTM put-credit-spread on Alpaca option bars.

The LSTM still decides WHEN (vol forecast > 0.5). WHAT is a defined-risk
put credit spread priced from historical option closes, for AAPL and NVDA.

Writes dashboard/hourly_lstm_pcs_{SYMBOL}.jsonl with book_equity.

Usage:
  PYTHONPATH=. python scripts/run_lstm_options.py
'''
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.options.alpaca_options import OptionBarCache
from src.options.put_spread import replay_put_credit_spreads
from src.replay import write_log_rows
from src.strategy.bridges.lstm_pcs import LstmPutCreditSpreadStrategy

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
DASHBOARD = ROOT / "dashboard"
META_PATH = DASHBOARD / "meta.json"
CACHE = ROOT / "data_cache" / "options"
SYMBOLS = ["AAPL", "NVDA"]
BUDGET = Decimal("80000")
STARTING_CASH = Decimal("100000")
STRIKE_STEP = {"AAPL": 2.5, "NVDA": 2.5}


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


def bars_from_hourly_log(path: Path) -> list[MarketBar]:
    bars: list[MarketBar] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        close = Decimal(row["close"])
        bars.append(
            MarketBar(
                symbol=row["symbol"],
                timestamp=datetime.fromisoformat(row["time"]),
                resolution=TimeResolution.HOURLY,
                open=Decimal(row.get("open", row["close"])),
                high=Decimal(row.get("high", row["close"])),
                low=Decimal(row.get("low", row["close"])),
                close=close,
                volume=Decimal(row.get("volume", "0")),
            )
        )
    return bars


def main() -> None:
    env = load_env()
    key = env.get("ALPACA_API_KEY")
    secret = env.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("ALPACA_API_KEY and ALPACA_SECRET_KEY required")
    cache = OptionBarCache(key, secret, CACHE)

    for symbol in SYMBOLS:
        src = DASHBOARD / f"hourly_sma_crossover_{symbol}.jsonl"
        if not src.exists():
            raise SystemExit(f"missing underlying bars {src}; run the live/hourly replay first")
        bars = bars_from_hourly_log(src)
        print(f"{symbol} underlying bars={len(bars)}", flush=True)
        strategy = LstmPutCreditSpreadStrategy(symbol, use_keras=False, buffer_size=500, retrain_every=60)
        step = STRIKE_STEP.get(symbol, 2.5)
        wanted: dict = {}
        for bar in bars:
            strategy.on_bar(bar)
            wanted[bar.timestamp] = bool(strategy._forecast_vol_up())

        def want(bar: MarketBar) -> bool:
            return wanted.get(bar.timestamp, False)

        def quote_fetch(occ: str, day: date) -> float | None:
            if occ not in cache._series:
                start = day - timedelta(days=5)
                end = day + timedelta(days=120)
                print(f"  fetch {occ}", flush=True)
                cache.ensure(occ, start, end)
            return cache.price(occ, day)

        rows = replay_put_credit_spreads(
            bars,
            quote_fetch,
            budget=BUDGET,
            want_spread=want,
            strike_step=step,
            root=symbol,
            starting_cash=STARTING_CASH,
        )
        out = DASHBOARD / f"hourly_lstm_pcs_{symbol}.jsonl"
        write_log_rows(out, rows)
        opens = sum(1 for r in rows if r.get("fill") and r["fill"]["side"] == "SELL")
        closes = sum(1 for r in rows if r.get("fill") and r["fill"]["side"] == "BUY")
        end_eq = Decimal(rows[-1]["book_equity"])
        pnl = end_eq - STARTING_CASH
        print(
            f"{symbol} spreads opened={opens} closed={closes} "
            f"equity={end_eq:.2f} pnl={pnl:+.2f} → {out.name}",
            flush=True,
        )

    if META_PATH.exists():
        meta = json.loads(META_PATH.read_text())
        books = meta.setdefault("books", {})
        for symbol in SYMBOLS:
            book = books.setdefault(symbol, {"strategies": {}})
            book.setdefault("strategies", {})["lstm_pcs"] = {
                "id": f"lstm_pcs_{symbol.lower()}",
                "log": f"hourly_lstm_pcs_{symbol}.jsonl",
                "hourly_log": f"hourly_lstm_pcs_{symbol}.jsonl",
                "source": "external/lstm-put-credit-spread + Alpaca option bars",
                "budget": str(BUDGET),
                "structure": "put credit spread",
            }
        meta["lstm_options"] = True
        META_PATH.write_text(json.dumps(meta, indent=2) + "\n")
        print("updated meta.json", flush=True)


if __name__ == "__main__":
    main()
