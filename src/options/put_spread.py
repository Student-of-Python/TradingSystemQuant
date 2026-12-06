'''
Put credit spread ledger for the LSTM options strategy.

Mirrors external/lstm-put-credit-spread/main.py:
  short a higher-strike put, long a lower strike (about 95% of the short strike),
  expiry about 50–100 days, enter only when net credit / width >= 5%.
Risk per spread is (K_short - K_long) * 100. Contract count is sized so that
max loss stays within `budget`.
'''
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

from src.data.domain.value import MarketBar

QuoteFn = Callable[[str, date], float | None]
MULTIPLIER = Decimal("100")
MIN_PREMIUM_PCT = Decimal("0.05")
K2_RATIO = Decimal("0.95")
MIN_EXPIRY_DAYS = 50
MAX_EXPIRY_DAYS = 100
STOP_LOSS_PCT = Decimal("-2.5")


def occ_put(root: str, expiry: date, strike: float) -> str:
    '''Alpaca OCC symbol, e.g. AAPL261218P00330000.'''
    strike_thou = int(round(strike * 1000))
    return f"{root}{expiry:%y%m%d}P{strike_thou:08d}"


def snap_strike(price: float, step: float) -> float:
    return round(round(price / step) * step, 2)


def friday_on_or_after(day: date) -> date:
    return day + timedelta(days=(4 - day.weekday()) % 7)


def target_expiry(day: date) -> date:
    raw = day + timedelta(days=(MIN_EXPIRY_DAYS + MAX_EXPIRY_DAYS) // 2)
    expiry = friday_on_or_after(raw)
    if (expiry - day).days < MIN_EXPIRY_DAYS:
        expiry = friday_on_or_after(day + timedelta(days=MIN_EXPIRY_DAYS))
    if (expiry - day).days > MAX_EXPIRY_DAYS:
        expiry = friday_on_or_after(day + timedelta(days=MIN_EXPIRY_DAYS))
    return expiry


def candidate_pairs(spot: float, step: float) -> list[tuple[float, float]]:
    '''A few OTM put pairs under spot. Long strike stays within 5% of the short strike.'''
    pairs: list[tuple[float, float]] = []
    for mult in (0.98, 0.95, 0.92):
        k1 = snap_strike(spot * mult, step)
        if k1 >= spot:
            k1 = snap_strike(spot - step, step)
        k2 = snap_strike(float(Decimal(str(k1)) * K2_RATIO), step)
        if k2 >= k1:
            k2 = snap_strike(k1 - step, step)
        if k2 <= 0 or k2 >= k1:
            continue
        # Reject pairs wider than the 95% rule allows.
        if k2 + 1e-9 < float(Decimal(str(k1)) * K2_RATIO):
            k2 = snap_strike(k1 - step, step)
        pair = (round(k1, 2), round(k2, 2))
        if pair[0] > pair[1] and pair not in pairs:
            pairs.append(pair)
    return pairs


@dataclass
class OpenSpread:
    short_symbol: str
    long_symbol: str
    k1: float
    k2: float
    expiry: date
    contracts: int
    credit: Decimal  # dollars received
    opened: date


def _contracts_for(budget: Decimal, k1: float, k2: float) -> int:
    width = Decimal(str(k1 - k2))
    max_loss = width * MULTIPLIER
    if max_loss <= 0:
        return 0
    return int((budget / max_loss).to_integral_value(rounding=ROUND_DOWN))


def _debit(short_px: float, long_px: float, contracts: int) -> Decimal:
    return (Decimal(str(short_px)) - Decimal(str(long_px))) * MULTIPLIER * contracts


def replay_put_credit_spreads(
    bars: Sequence[MarketBar],
    quote: QuoteFn,
    *,
    budget: Decimal,
    want_spread: Callable[[MarketBar], bool],
    strike_step: float = 2.5,
    root: str | None = None,
    starting_cash: Decimal = Decimal("100000"),
) -> list[dict]:
    '''
    Walk underlying bars. Decisions happen on the last bar of each UTC day.
    `quote(occ_symbol, day)` returns the option premium per share, or None.
    Every bar is logged with book_equity so the dashboard can plot the option book.
    '''
    if not bars:
        return []
    underlying = root or bars[0].symbol
    cash = starting_cash
    position: OpenSpread | None = None
    last_debit = Decimal("0")
    rows: list[dict] = []

    last_of_day: set[datetime] = set()
    by_day: dict[date, list] = {}
    for bar in bars:
        by_day.setdefault(bar.timestamp.date(), []).append(bar)
    for day_bars in by_day.values():
        last_of_day.add(max(day_bars, key=lambda b: b.timestamp).timestamp)

    def mark(day: date) -> Decimal | None:
        if position is None:
            return Decimal("0")
        short_px = quote(position.short_symbol, day)
        long_px = quote(position.long_symbol, day)
        if short_px is None or long_px is None:
            return None
        return _debit(short_px, long_px, position.contracts)

    def close_position(day: date, reason: str, bar: MarketBar) -> dict | None:
        nonlocal cash, position
        if position is None:
            return None
        debit = mark(day)
        if debit is None:
            # Expired or no quote: settle on intrinsic value.
            spot = float(bar.close)
            short_px = max(position.k1 - spot, 0.0)
            long_px = max(position.k2 - spot, 0.0)
            debit = _debit(short_px, long_px, position.contracts)
            reason = reason + " intrinsic"
        pnl = position.credit - debit
        cash -= debit
        fill = {
            "side": "BUY",
            "quantity": str(position.contracts),
            "price": str(debit / MULTIPLIER / position.contracts) if position.contracts else "0",
            "timestamp": bar.timestamp.isoformat(),
            "strategy": f"lstm_pcs_{underlying.lower()}",
            "trade_pnl": str(pnl),
            "detail": (
                f"close {reason} short {position.short_symbol} "
                f"long {position.long_symbol} x{position.contracts}"
            ),
        }
        position = None
        return fill

    for bar in bars:
        day = bar.timestamp.date()
        fill = None
        if bar.timestamp in last_of_day:
            if position is not None and (day >= position.expiry):
                fill = close_position(day, "expiry", bar)
            elif position is not None:
                debit = mark(day)
                if debit is not None and position.credit > 0:
                    unrealized = position.credit - debit
                    if unrealized / position.credit <= STOP_LOSS_PCT:
                        fill = close_position(day, "stop", bar)
            want = bool(want_spread(bar))
            if position is not None and not want and fill is None:
                fill = close_position(day, "signal", bar)
            if position is None and want and fill is None:
                fill = _try_open(bar, day, underlying, budget, strike_step, quote, cash)
                if fill is not None:
                    position = fill.pop("_position")  # type: ignore[arg-type]
                    cash += position.credit

        debit_now = mark(day) if position is not None else Decimal("0")
        if debit_now is None:
            debit_now = last_debit
        else:
            last_debit = debit_now
        equity = cash - debit_now
        rows.append({
            "time": bar.timestamp.isoformat(),
            "symbol": bar.symbol,
            "open": str(bar.open),
            "high": str(bar.high),
            "low": str(bar.low),
            "close": str(bar.close),
            "volume": str(bar.volume),
            "strategy": f"lstm_pcs_{underlying.lower()}",
            "fill": fill,
            "book_equity": str(equity),
        })
    return rows


def _try_open(bar, day, underlying, budget, strike_step, quote, cash):
    expiry = target_expiry(day)
    spot = float(bar.close)
    best = None
    for k1, k2 in candidate_pairs(spot, strike_step):
        contracts = _contracts_for(budget, k1, k2)
        if contracts < 1:
            continue
        short_sym = occ_put(underlying, expiry, k1)
        long_sym = occ_put(underlying, expiry, k2)
        short_px = quote(short_sym, day)
        long_px = quote(long_sym, day)
        if short_px is None or long_px is None:
            continue
        if short_px <= long_px:
            continue
        width = Decimal(str(k1 - k2))
        credit_per_share = Decimal(str(short_px)) - Decimal(str(long_px))
        if width <= 0 or credit_per_share / width < MIN_PREMIUM_PCT:
            continue
        credit = credit_per_share * MULTIPLIER * contracts
        # Prefer the closest OTM short strike that clears the premium test.
        best = (k1, k2, contracts, short_sym, long_sym, credit, short_px, long_px)
        break
    if best is None:
        return None
    k1, k2, contracts, short_sym, long_sym, credit, short_px, long_px = best
    position = OpenSpread(short_sym, long_sym, k1, k2, expiry, contracts, credit, day)
    return {
        "side": "SELL",
        "quantity": str(contracts),
        "price": str((Decimal(str(short_px)) - Decimal(str(long_px)))),
        "timestamp": bar.timestamp.isoformat(),
        "strategy": f"lstm_pcs_{underlying.lower()}",
        "detail": f"open short {short_sym} long {long_sym} x{contracts} credit ${credit:.2f}",
        "_position": position,
    }
