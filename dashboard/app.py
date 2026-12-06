'''
FakeBroker strategy dashboard: SMA, mean reversion, MARL meta, LSTM PCS.

Google-style range buttons (1H … 1Y / MAX). Short ranges prefer live minute
logs; longer ranges use hourly replay logs when present.
Does not import strategy, broker, or Alpaca.

  streamlit run dashboard/app.py
'''
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

DASHBOARD = Path(__file__).resolve().parent
META_PATH = DASHBOARD / "meta.json"
DEFAULT_CASH = Decimal("100000")
REFRESH_EVERY = "15s"

RANGES: dict[str, timedelta | None] = {
    "1H": timedelta(hours=1),
    "1D": timedelta(days=1),
    "5D": timedelta(days=5),
    "1M": timedelta(days=30),
    "3M": timedelta(days=91),
    "6M": timedelta(days=182),
    "1Y": timedelta(days=365),
    "MAX": None,
}
SHORT_RANGES = {"1H", "1D", "5D"}

# Canonical strategy cards shown on the dashboard.
# Live/hourly files are per symbol: live_{key}_{SYMBOL}.jsonl
# AAPL still falls back to the original filenames.
STRATEGIES: dict[str, dict] = {
    "sma_crossover": {"label": "SMA crossover"},
    "mean_reversion": {"label": "Mean reversion"},
    "marl_meta": {"label": "MARL meta"},
    "lstm_pcs": {"label": "LSTM put credit spread"},
}
AAPL_LEGACY_LIVE = {
    "sma_crossover": "live_sma.jsonl",
    "mean_reversion": "live_mean_reversion.jsonl",
    "marl_meta": "live_marl.jsonl",
    "lstm_pcs": "live_lstm.jsonl",
}
AAPL_LEGACY_HOURLY = {
    "sma_crossover": "sma_replay_log.jsonl",
    "mean_reversion": "mean_reversion_replay_log.jsonl",
    "marl_meta": "linked_marl_meta.jsonl",
    "lstm_pcs": "linked_lstm_pcs.jsonl",
}


def load_meta() -> dict:
    if not META_PATH.exists():
        return {}
    return json.loads(META_PATH.read_text(encoding="utf-8"))


def load_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def parse_ts(value: str) -> datetime:
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts


def axis_format(range_key: str) -> str:
    if range_key == "1H":
        return "%H:%M"
    if range_key in {"1D", "5D"}:
        return "%b %d %H:%M"
    if range_key in {"1M", "3M"}:
        return "%b %d"
    return "%b %Y"


def _first_existing(candidates: list[Path]) -> Path:
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def live_path(key: str, symbol: str) -> Path:
    names = [f"live_{key}_{symbol}.jsonl"]
    if symbol == "AAPL":
        names.append(AAPL_LEGACY_LIVE[key])
    return _first_existing([DASHBOARD / name for name in names])


def hourly_path(key: str, symbol: str = "AAPL") -> Path:
    names = [f"hourly_{key}_{symbol}.jsonl"]
    if symbol == "AAPL":
        names.append(AAPL_LEGACY_HOURLY[key])
        if key == "sma_crossover":
            names.append("replay_log.jsonl")
    return _first_existing([DASHBOARD / name for name in names])


def resolve_log(key: str, symbol: str, meta_strategies: dict, prefer_live: bool) -> Path:
    # LSTM book is the options replay (daily marks), not the stock proxy.
    if key == "lstm_pcs":
        return hourly_path(key, symbol)
    meta = meta_strategies.get(key, {})
    meta_log = DASHBOARD / meta["log"] if meta.get("log") else None
    live = live_path(key, symbol)
    hourly = hourly_path(key, symbol)

    if prefer_live and live.exists():
        return live
    if not prefer_live and hourly.exists():
        return hourly
    if live.exists():
        return live
    if hourly.exists():
        return hourly
    if meta_log and meta_log.exists():
        return meta_log
    return live if prefer_live else hourly


def choose_paths(range_key: str, symbol: str, meta_strategies: dict) -> tuple[dict[str, Path], str]:
    live_ready = all(live_path(key, symbol).exists() for key in STRATEGIES)
    hourly_ready = all(hourly_path(key, symbol).exists() for key in STRATEGIES)
    prefer_live = range_key in SHORT_RANGES
    if prefer_live and live_ready:
        source = "MINUTE (live)"
        prefer = True
    elif not prefer_live and hourly_ready:
        source = "HOURLY"
        prefer = False
    elif live_ready:
        source = "MINUTE (live)"
        prefer = True
    else:
        source = "MIXED"
        prefer = prefer_live

    paths = {key: resolve_log(key, symbol, meta_strategies, prefer) for key in STRATEGIES}
    return paths, source


def strategy_detail(key: str, meta: dict) -> str:
    if key == "sma_crossover":
        return f"SMA {meta.get('short_window', '?')} / {meta.get('long_window', '?')}"
    if key == "mean_reversion":
        return (
            f"SMA period {meta.get('period', '?')} · "
            f"buy {meta.get('entry_pct', '?')} below mean · "
            f"sell {meta.get('exit_pct', '0')} above mean"
        )
    if key == "marl_meta":
        return meta.get("source", "external/MARL_strategy") + " · blended agent weights"
    if key == "lstm_pcs":
        return "Alpaca put credit spread · short higher put, long lower put · LSTM vol gate"
    return meta.get("id", key)


def filter_window(
    price_df: pd.DataFrame,
    fills_df: pd.DataFrame,
    range_key: str,
) -> tuple[pd.DataFrame, pd.DataFrame, datetime | None, datetime | None]:
    if price_df.empty:
        return price_df, fills_df, None, None
    end = price_df["time"].max()
    if end.tzinfo is None:
        end = end.tz_localize("UTC")
    delta = RANGES[range_key]
    if delta is None:
        start = price_df["time"].min()
    else:
        start = end - delta
    price_win = price_df[(price_df["time"] >= start) & (price_df["time"] <= end)].copy()
    if fills_df.empty:
        fills_win = fills_df
    else:
        fills_win = fills_df[(fills_df["time"] >= start) & (fills_df["time"] <= end)].copy()
    return price_win, fills_win, start.to_pydatetime() if hasattr(start, "to_pydatetime") else start, end.to_pydatetime()


def window_stats(price_df: pd.DataFrame) -> dict:
    if price_df.empty:
        return {}
    first = price_df.iloc[0]
    last = price_df.iloc[-1]
    price_chg = float(last["close"] - first["close"])
    equity_chg = float(last["equity"] - first["equity"])
    start_eq = float(first["equity"]) or 1.0
    return {
        "bars": len(price_df),
        "from": first["time"],
        "to": last["time"],
        "price_start": float(first["close"]),
        "price_end": float(last["close"]),
        "price_chg": price_chg,
        "price_chg_pct": price_chg / float(first["close"]) * 100 if first["close"] else 0.0,
        "equity_start": float(first["equity"]),
        "equity_end": float(last["equity"]),
        "equity_chg": equity_chg,
        "equity_chg_pct": equity_chg / start_eq * 100,
        "pnl_end": float(last["pnl"]),
        "max_drawdown": float(price_df["drawdown"].max()),
    }


def build_tables(rows: list[dict], starting_cash: Decimal) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    cash = starting_cash
    shares = Decimal("0")
    peak = starting_cash
    max_drawdown = Decimal("0")

    price_rows: list[dict] = []
    fill_rows: list[dict] = []
    realized = Decimal("0")
    wins = 0
    losses = 0
    open_entry: Decimal | None = None

    for row in rows:
        ts = parse_ts(row["time"])
        close = Decimal(row["close"])
        fill = row.get("fill")

        buy_marker = None
        sell_marker = None
        trade_pnl = None

        if fill is not None and row.get("book_equity") is not None:
            side = fill["side"]
            marker = float(close)
            if side == "BUY":
                buy_marker = marker
            else:
                sell_marker = marker
            if fill.get("trade_pnl") is not None:
                trade_pnl = Decimal(str(fill["trade_pnl"]))
                realized += trade_pnl
                if trade_pnl >= 0:
                    wins += 1
                else:
                    losses += 1
            fill_rows.append({
                "time": ts,
                "side": side,
                "quantity": float(fill.get("quantity") or 0),
                "price": float(fill.get("price") or 0),
                "trade_pnl": float(trade_pnl) if trade_pnl is not None else None,
                "detail": fill.get("detail") or "",
                "cash_after": None,
                "shares_after": None,
            })
        elif fill is not None:
            qty = Decimal(fill["quantity"])
            price = Decimal(fill["price"])
            side = fill["side"]
            if side == "BUY":
                cash -= qty * price
                shares += qty
                buy_marker = float(price)
                open_entry = price
            else:
                cash += qty * price
                shares -= qty
                sell_marker = float(price)
                if open_entry is not None:
                    trade_pnl = (price - open_entry) * qty
                    realized += trade_pnl
                    if trade_pnl >= 0:
                        wins += 1
                    else:
                        losses += 1
                    open_entry = None
            fill_rows.append({
                "time": ts,
                "side": side,
                "quantity": float(qty),
                "price": float(price),
                "trade_pnl": float(trade_pnl) if trade_pnl is not None else None,
                "cash_after": float(cash),
                "shares_after": float(shares),
            })

        if row.get("book_equity") is not None:
            equity = Decimal(str(row["book_equity"]))
        else:
            equity = cash + shares * close
        if equity > peak:
            peak = equity
        drawdown = peak - equity
        if drawdown > max_drawdown:
            max_drawdown = drawdown

        price_rows.append({
            "time": ts,
            "close": float(close),
            "buy": buy_marker,
            "sell": sell_marker,
            "equity": float(equity),
            "pnl": float(equity - starting_cash),
            "drawdown": float(drawdown),
        })

    ending = Decimal(str(price_rows[-1]["equity"])) if price_rows else starting_cash
    total_pnl = ending - starting_cash
    stats = {
        "starting_cash": float(starting_cash),
        "ending_equity": float(ending),
        "total_pnl": float(total_pnl),
        "total_pnl_pct": float(total_pnl / starting_cash * 100) if starting_cash else 0.0,
        "realized_pnl": float(realized),
        "unrealized_pnl": float(total_pnl - realized),
        "max_drawdown": float(max_drawdown),
        "wins": wins,
        "losses": losses,
        "shares": float(shares),
        "cash": float(cash),
    }
    return pd.DataFrame(price_rows), pd.DataFrame(fill_rows), stats


def money(value: float) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}${value:,.2f}"


def time_axis(range_key: str) -> alt.X:
    return alt.X(
        "time:T",
        title="Time (UTC)",
        axis=alt.Axis(format=axis_format(range_key), labelAngle=-35, labelOverlap=True),
    )


def price_chart(price_df: pd.DataFrame, range_key: str) -> alt.Chart:
    x = time_axis(range_key)
    base = alt.Chart(price_df).encode(x=x)
    layers = [
        base.mark_line(color="#1f77b4", strokeWidth=1.2).encode(
            y=alt.Y("close:Q", title="Price", scale=alt.Scale(zero=False)),
            tooltip=[
                alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                alt.Tooltip("close:Q", title="Close", format=".2f"),
                alt.Tooltip("pnl:Q", title="P&L", format=".2f"),
            ],
        )
    ]
    buys = price_df.dropna(subset=["buy"])
    sells = price_df.dropna(subset=["sell"])
    if not buys.empty:
        layers.append(
            alt.Chart(buys)
            .mark_point(color="#2ca02c", size=70, shape="triangle-up", filled=True)
            .encode(
                x=x,
                y="buy:Q",
                tooltip=[
                    alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("buy:Q", title="Buy", format=".2f"),
                ],
            )
        )
    if not sells.empty:
        layers.append(
            alt.Chart(sells)
            .mark_point(color="#d62728", size=70, shape="triangle-down", filled=True)
            .encode(
                x=x,
                y="sell:Q",
                tooltip=[
                    alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("sell:Q", title="Sell", format=".2f"),
                ],
            )
        )
    return alt.layer(*layers).properties(height=380).interactive()


def render_strategy(
    label: str,
    rows: list[dict],
    starting_cash: Decimal,
    detail: str,
    range_key: str,
    source_label: str,
) -> tuple[pd.DataFrame, dict]:
    st.subheader(label)
    st.caption(f"{detail} · source {source_label}")
    if not rows:
        st.warning(
            "No log for this strategy yet. "
            "Run `PYTHONPATH=. python scripts/run_live_fake.py` (live) "
            "or `PYTHONPATH=. python scripts/run_linked_strategies.py` (hourly)."
        )
        return pd.DataFrame(), {}

    price_full, fills_full, full_stats = build_tables(rows, starting_cash)
    price_df, fills_df, start, end = filter_window(price_full, fills_full, range_key)
    wstats = window_stats(price_df)

    if price_df.empty:
        st.warning(f"No bars in the {range_key} window.")
        return pd.DataFrame(), {}

    st.caption(
        f"Window {wstats['from'].strftime('%Y-%m-%d %H:%M')} → "
        f"{wstats['to'].strftime('%Y-%m-%d %H:%M')} UTC · {wstats['bars']} bars"
    )

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Bars in range", wstats["bars"])
    c2.metric("Trades in range", len(fills_df))
    c3.metric(
        "Price",
        f"${wstats['price_end']:,.2f}",
        f"{wstats['price_chg']:+.2f} ({wstats['price_chg_pct']:+.2f}%)",
    )
    c4.metric(
        "Equity change",
        money(wstats["equity_chg"]),
        f"{wstats['equity_chg_pct']:+.2f}%",
    )
    c5.metric("Max drawdown (range)", f"${wstats['max_drawdown']:,.2f}")

    c6, c7, c8, c9 = st.columns(4)
    c6.metric("Ending equity (book)", f"${full_stats['ending_equity']:,.2f}", money(full_stats["total_pnl"]))
    c7.metric("Realized P&L (book)", money(full_stats["realized_pnl"]))
    c8.metric("Win / loss sells", f"{full_stats['wins']} / {full_stats['losses']}")
    c9.metric("Cash / shares", f"${full_stats['cash']:,.2f} / {full_stats['shares']:g}")

    st.altair_chart(price_chart(price_df, range_key), use_container_width=True)

    x = time_axis(range_key)
    left, right = st.columns(2)
    with left:
        st.markdown("**Equity**")
        st.altair_chart(
            alt.Chart(price_df)
            .mark_line(color="#9467bd", strokeWidth=1.4)
            .encode(
                x=x,
                y=alt.Y("equity:Q", title="Equity ($)", scale=alt.Scale(zero=False)),
                tooltip=[
                    alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("equity:Q", format=".2f"),
                    alt.Tooltip("pnl:Q", format=".2f"),
                ],
            )
            .properties(height=280)
            .interactive(),
            use_container_width=True,
        )
    with right:
        st.markdown("**P&L**")
        st.altair_chart(
            alt.Chart(price_df)
            .mark_area(color="#17becf", opacity=0.45, line=True)
            .encode(
                x=x,
                y=alt.Y("pnl:Q", title="P&L ($)"),
                tooltip=[
                    alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("pnl:Q", format=".2f"),
                ],
            )
            .properties(height=280)
            .interactive(),
            use_container_width=True,
        )

    st.markdown("**Drawdown**")
    st.altair_chart(
        alt.Chart(price_df)
        .mark_area(color="#d62728", opacity=0.35, line=True)
        .encode(
            x=x,
            y=alt.Y("drawdown:Q", title="Drawdown ($)"),
            tooltip=[
                alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                alt.Tooltip("drawdown:Q", format=".2f"),
            ],
        )
        .properties(height=200)
        .interactive(),
        use_container_width=True,
    )

    st.markdown("**Trade log (this range)**")
    if fills_df.empty:
        st.write("No fills in this window.")
    else:
        show = fills_df.copy()
        show["time"] = pd.to_datetime(show["time"], utc=True).dt.strftime("%Y-%m-%d %H:%M UTC")
        st.dataframe(show, use_container_width=True, hide_index=True)

    return price_df, {**full_stats, **{f"window_{k}": v for k, v in wstats.items() if k not in {"from", "to"}}}


def main() -> None:
    st.set_page_config(page_title="Strategy Replay", layout="wide")
    meta = load_meta()
    timeframe = meta.get("timeframe", "HOURLY")
    lookback = meta.get("lookback_days", "?")
    starting_cash = Decimal(str(meta.get("starting_cash", DEFAULT_CASH)))
    is_live = bool(meta.get("live")) or timeframe == "MINUTE"
    symbol_options = meta.get("symbols") or ["AAPL", "NVDA"]
    allocation = meta.get("allocation_pct", "0.80")

    st.title("FakeBroker Strategy Replay")
    picked = st.selectbox("Symbol", symbol_options, key="dash_symbol")
    if is_live:
        st.caption(
            f"{picked} · live minutes · {lookback}-day hourly warmup · "
            f"{allocation} of ${float(starting_cash):,.0f} per signal (share count follows price) · "
            "1H/1D/5D use minute bars · 1M–1Y use hourly history · refreshes every 15s"
        )
    else:
        st.caption(
            f"{picked} · {timeframe} bars · last {lookback} days · "
            f"{allocation} of cash per signal · FakeBroker fills at bar close"
        )

    range_options = list(RANGES.keys())
    default_range = "5D" if is_live else "3M"

    st.markdown("**Range**")
    range_key = st.segmented_control(
        "Range",
        options=range_options,
        default=default_range,
        key="chart_range",
        label_visibility="collapsed",
    )
    if range_key is None:
        range_key = default_range

    @st.fragment(run_every=REFRESH_EVERY)
    def live_charts() -> None:
        latest_meta = load_meta()
        symbol = st.session_state.get("dash_symbol") or (latest_meta.get("symbols") or ["AAPL"])[0]
        book = (latest_meta.get("books") or {}).get(symbol, {})
        latest_strategies = book.get("strategies") or (
            latest_meta.get("strategies", {}) if symbol == "AAPL" else {}
        )
        cash = Decimal(str(latest_meta.get("starting_cash", starting_cash)))
        selected = st.session_state.get("chart_range") or default_range

        paths, source_label = choose_paths(selected, symbol, latest_strategies)
        last_bar = book.get("last_bar") or (latest_meta.get("last_bar") if symbol == "AAPL" else None)
        bar_count = book.get("bars", latest_meta.get("bars", "?"))
        if last_bar:
            st.caption(
                f"**{symbol}** · range **{selected}** · data {source_label} · "
                f"last live bar {last_bar} · live bars={bar_count}"
            )
        else:
            st.caption(f"**{symbol}** · range **{selected}** · data {source_label}")

        tab_labels = ["Compare"] + [STRATEGIES[k]["label"] for k in STRATEGIES]
        tabs = st.tabs(tab_labels)
        rendered: dict[str, tuple[pd.DataFrame, dict]] = {}

        for key, tab in zip(STRATEGIES.keys(), tabs[1:]):
            with tab:
                rows = load_rows(paths[key])
                detail = strategy_detail(key, latest_strategies.get(key, {}))
                path_source = source_label
                if "live" in paths[key].name:
                    path_source = "MINUTE (live)"
                elif "linked" in paths[key].name or "replay" in paths[key].name:
                    path_source = "HOURLY"
                rendered[key] = render_strategy(
                    STRATEGIES[key]["label"],
                    rows,
                    cash,
                    detail,
                    selected,
                    path_source,
                )

        with tabs[0]:
            if all(df.empty for df, _ in rendered.values()):
                st.warning(
                    "Run `PYTHONPATH=. python scripts/run_live_fake.py` for live minutes, "
                    "or `PYTHONPATH=. python scripts/run_linked_strategies.py` for hourly history."
                )
                return

            metric_cols = st.columns(len(STRATEGIES))
            for col, key in zip(metric_cols, STRATEGIES):
                _, stats = rendered[key]
                with col:
                    st.metric(
                        f"{STRATEGIES[key]['label']} equity Δ",
                        money(stats.get("window_equity_chg", 0.0)) if stats else "n/a",
                        f"{stats.get('window_equity_chg_pct', 0):+.2f}%" if stats else None,
                    )

            frames = []
            for key, (df, _) in rendered.items():
                if df.empty:
                    continue
                part = df[["time", "equity", "close"]].copy()
                part["strategy"] = STRATEGIES[key]["label"]
                frames.append(part)
            if not frames:
                return
            combined = pd.concat(frames, ignore_index=True)
            x = time_axis(selected)

            st.subheader("Equity comparison")
            st.altair_chart(
                alt.Chart(combined)
                .mark_line(strokeWidth=1.5)
                .encode(
                    x=x,
                    y=alt.Y("equity:Q", title="Equity ($)", scale=alt.Scale(zero=False)),
                    color=alt.Color("strategy:N", title="Strategy"),
                    tooltip=[
                        alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                        "strategy:N",
                        alt.Tooltip("equity:Q", format=".2f"),
                    ],
                )
                .properties(height=360)
                .interactive(),
                use_container_width=True,
            )

            st.subheader("Shared price series")
            price_only = combined.drop_duplicates(subset=["time"])[["time", "close"]]
            st.altair_chart(
                alt.Chart(price_only)
                .mark_line(color="#1f77b4", strokeWidth=1.2)
                .encode(
                    x=x,
                    y=alt.Y("close:Q", title="Price", scale=alt.Scale(zero=False)),
                    tooltip=[
                        alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M"),
                        alt.Tooltip("close:Q", format=".2f"),
                    ],
                )
                .properties(height=280)
                .interactive(),
                use_container_width=True,
            )

    live_charts()


if __name__ == "__main__":
    main()
