'''
Live FakeBroker demo for AAPL and NVDA.

Each strategy deploys ALLOCATION of starting cash per signal (share count
tracks price). One year of hourly OHLCV warms the books; websocket minutes
update the live logs.

Does not place Alpaca paper orders.

Usage:
  PYTHONPATH=. python scripts/run_live_fake.py
'''
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from src.data.adapters.alpaca import AlpacaDataFeed
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.replay import FakeReplaySession, append_log_rows, replay_bars, write_log_rows
from src.strategy.bridges.marl import MarlMetaStrategy
from src.strategy.mean_reversion import MeanReversionStrategy
from src.strategy.sma_crossover import SmaCrossOverStrategy

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
DASHBOARD = ROOT / "dashboard"
META_PATH = DASHBOARD / "meta.json"

SYMBOLS = ["AAPL", "NVDA"]
HISTORY_DAYS = 365
MINUTE_SEED_DAYS = 14
TICK_SECONDS = 5
STARTING_CASH = Decimal("100000")
ALLOCATION = Decimal("0.80")
BUDGET = (STARTING_CASH * ALLOCATION).quantize(Decimal("0.01"))

SMA_SHORT = 5
SMA_LONG = 20
MR_PERIOD = 20
MR_ENTRY_PCT = Decimal("0.01")
MR_EXIT_PCT = Decimal("0")

# LSTM put-credit-spread is owned by scripts/run_lstm_options.py (real option bars).
STRATEGY_KEYS = ("sma_crossover", "mean_reversion", "marl_meta")


def log(msg: str) -> None:
    print(msg, flush=True)


def live_log(symbol: str, key: str) -> Path:
    return DASHBOARD / f"live_{key}_{symbol}.jsonl"


def hourly_log(symbol: str, key: str) -> Path:
    return DASHBOARD / f"hourly_{key}_{symbol}.jsonl"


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


def load_log_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def log_has_volume(rows: list[dict]) -> bool:
    return bool(rows) and "volume" in rows[0]


def bars_from_log_rows(rows: list[dict]) -> list[MarketBar]:
    bars: list[MarketBar] = []
    for row in rows:
        close = Decimal(row["close"])
        bars.append(
            MarketBar(
                symbol=row["symbol"],
                timestamp=datetime.fromisoformat(row["time"]),
                resolution=TimeResolution.MINUTE,
                open=Decimal(row["open"]) if "open" in row else close,
                high=Decimal(row["high"]) if "high" in row else close,
                low=Decimal(row["low"]) if "low" in row else close,
                close=close,
                volume=Decimal(row["volume"]) if "volume" in row else Decimal("0"),
            )
        )
    return bars


def build_strategies(symbol: str) -> dict:
    return {
        "sma_crossover": SmaCrossOverStrategy(
            symbol, short_window=SMA_SHORT, long_window=SMA_LONG, budget=BUDGET
        ),
        "mean_reversion": MeanReversionStrategy(
            symbol,
            period=MR_PERIOD,
            entry_pct=MR_ENTRY_PCT,
            exit_pct=MR_EXIT_PCT,
            budget=BUDGET,
        ),
        "marl_meta": MarlMetaStrategy(symbol, budget=BUDGET),
    }


def count_fills(path: Path) -> int:
    return sum(1 for row in load_log_rows(path) if row.get("fill") is not None)


def strategy_meta(symbol: str, strategies: dict) -> dict:
    block = {}
    sources = {
        "sma_crossover": "built-in",
        "mean_reversion": "built-in",
        "marl_meta": "external/MARL_strategy",
        "lstm_pcs": "external/lstm-put-credit-spread",
    }
    for key in STRATEGY_KEYS:
        entry = {
            "id": strategies[key].strategy_id,
            "log": live_log(symbol, key).name,
            "hourly_log": hourly_log(symbol, key).name,
            "fills": count_fills(live_log(symbol, key)),
            "budget": str(BUDGET),
            "source": sources[key],
        }
        if key == "sma_crossover":
            entry.update({"short_window": SMA_SHORT, "long_window": SMA_LONG})
        if key == "mean_reversion":
            entry.update({"period": MR_PERIOD, "entry_pct": str(MR_ENTRY_PCT), "exit_pct": str(MR_EXIT_PCT)})
        block[key] = entry
    return block


def write_meta(books: dict) -> None:
    # Use AAPL as the headline bar clock when present.
    primary = books.get("AAPL") or next(iter(books.values()))
    meta = {
        "symbols": list(books),
        "symbol": "AAPL",
        "timeframe": TimeResolution.MINUTE.value,
        "lookback_days": HISTORY_DAYS,
        "minute_seed_days": MINUTE_SEED_DAYS,
        "starting_cash": str(STARTING_CASH),
        "allocation_pct": str(ALLOCATION),
        "budget": str(BUDGET),
        "bars": primary["bars"],
        "first_bar": primary["first_bar"],
        "last_bar": primary["last_bar"],
        "live": True,
        "linked": True,
        "ohlcv": True,
        "source": "1y hourly OHLCV warmup + websocket minutes",
        "books": {
            symbol: {
                "bars": info["bars"],
                "first_bar": info["first_bar"],
                "last_bar": info["last_bar"],
                "strategies": info["strategies"],
            }
            for symbol, info in books.items()
        },
    }
    META_PATH.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    env = load_env()
    key = env.get("ALPACA_API_KEY")
    secret = env.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set (or present in .env).")
    if env.get("ALPACA_PAPER", "true").strip().lower() == "false":
        raise SystemExit("Refusing to run: set ALPACA_PAPER=true for this FakeBroker demo.")

    feed = AlpacaDataFeed(key, secret)
    now = datetime.now(timezone.utc)
    hist_start = now - timedelta(days=HISTORY_DAYS)

    sessions: dict[str, dict[str, FakeReplaySession]] = {}
    strategies_by_symbol: dict[str, dict] = {}
    last_seen: dict[str, datetime | None] = {}
    meta_books: dict[str, dict] = {}

    try:
        for symbol in SYMBOLS:
            log(f"fetching {HISTORY_DAYS}d hourly OHLCV for {symbol}…")
            hourly = list(feed.get_historical_bars(symbol, hist_start, now, TimeResolution.HOURLY))
            if not hourly:
                raise SystemExit(f"Alpaca returned no hourly bars for {symbol}.")
            log(
                f"{symbol} hourly bars={len(hourly)} · "
                f"{hourly[0].timestamp.date()} → {hourly[-1].timestamp.date()} · "
                f"last volume={hourly[-1].volume}"
            )
            for name, strategy in build_strategies(symbol).items():
                rows = replay_bars(hourly, strategy, starting_cash=STARTING_CASH, log_path=hourly_log(symbol, name))
                fills = sum(1 for row in rows if row.get("fill"))
                log(f"hourly {symbol} {name}: fills={fills} → {hourly_log(symbol, name).name}")

            strategies = build_strategies(symbol)
            for strategy in strategies.values():
                strategy.on_warmup(hourly)
            book_sessions = {
                name: FakeReplaySession(strategy, starting_cash=STARTING_CASH)
                for name, strategy in strategies.items()
            }
            strategies_by_symbol[symbol] = strategies
            sessions[symbol] = book_sessions

            existing = load_log_rows(live_log(symbol, "sma_crossover"))
            seen: datetime | None = None
            if existing and log_has_volume(existing) and existing[0].get("symbol") == symbol:
                log(f"rebuilding {symbol} live books from {len(existing)} minute rows…")
                rebuilt = {name: [] for name in book_sessions}
                for bar in bars_from_log_rows(existing):
                    for name, session in book_sessions.items():
                        rebuilt[name].append(session.process_bar(bar))
                    seen = bar.timestamp
                for name, rows in rebuilt.items():
                    write_log_rows(live_log(symbol, name), rows)
                if seen is not None and seen + timedelta(minutes=1) < now:
                    gap = list(
                        feed.get_historical_bars(symbol, seen + timedelta(minutes=1), now, TimeResolution.MINUTE)
                    )
                    for bar in gap:
                        for name, session in book_sessions.items():
                            append_log_rows(live_log(symbol, name), [session.process_bar(bar)])
                        seen = bar.timestamp
                    log(f"{symbol} appended {len(gap)} gap minutes")
            else:
                start = now - timedelta(days=MINUTE_SEED_DAYS)
                log(f"{symbol} REST minute seed: last {MINUTE_SEED_DAYS} days…")
                seed = list(feed.get_historical_bars(symbol, start, now, TimeResolution.MINUTE))
                if not seed:
                    raise SystemExit(f"Alpaca returned no minute bars for {symbol}.")
                outs = {name: [] for name in book_sessions}
                for bar in seed:
                    for name, session in book_sessions.items():
                        outs[name].append(session.process_bar(bar))
                    seen = bar.timestamp
                for name, rows in outs.items():
                    write_log_rows(live_log(symbol, name), rows)
                log(f"{symbol} seeded {len(seed)} minutes · volume={seed[-1].volume}")

            last_seen[symbol] = seen
            sma_rows = load_log_rows(live_log(symbol, "sma_crossover"))
            meta_books[symbol] = {
                "bars": len(sma_rows),
                "first_bar": sma_rows[0]["time"] if sma_rows else None,
                "last_bar": sma_rows[-1]["time"] if sma_rows else None,
                "strategies": strategy_meta(symbol, strategies),
            }

        write_meta(meta_books)
        feed.start_stream(SYMBOLS)
        log(
            f"websocket live on {', '.join(SYMBOLS)} · budget ${BUDGET} "
            f"({ALLOCATION} of ${STARTING_CASH}) per signal · Ctrl-C to stop"
        )

        while True:
            incoming = sorted(feed.drain_live(), key=lambda bar: bar.timestamp)
            touched: set[str] = set()
            for bar in incoming:
                if bar.symbol not in sessions:
                    continue
                seen = last_seen.get(bar.symbol)
                if seen is not None and bar.timestamp <= seen:
                    continue
                for name, session in sessions[bar.symbol].items():
                    append_log_rows(live_log(bar.symbol, name), [session.process_bar(bar)])
                last_seen[bar.symbol] = bar.timestamp
                touched.add(bar.symbol)
                log(f"+ {bar.symbol} {bar.timestamp.isoformat()} close={bar.close} vol={bar.volume}")
            if touched:
                for symbol in touched:
                    sma_rows = load_log_rows(live_log(symbol, "sma_crossover"))
                    meta_books[symbol] = {
                        "bars": len(sma_rows),
                        "first_bar": sma_rows[0]["time"] if sma_rows else None,
                        "last_bar": sma_rows[-1]["time"] if sma_rows else None,
                        "strategies": strategy_meta(symbol, strategies_by_symbol[symbol]),
                    }
                write_meta(meta_books)
            time.sleep(TICK_SECONDS)
    except KeyboardInterrupt:
        log("\nstopping stream…")
    finally:
        feed.stop_stream()
        for book in sessions.values():
            for session in book.values():
                session.stop()


if __name__ == "__main__":
    main()
