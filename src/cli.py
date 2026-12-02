'''
src/cli.py

Minimal CLI runner for historical CSV backtest/simulation across the full TradingPipeline.
'''
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from src.audit import AuditorConfig, JsonLinesAuditor
from src.data.adapters.csv_feed import CsvDataFeed
from src.data.domain.enums import TimeResolution
from src.execution.adapters.fake_broker import FakeBroker
from src.pipeline import PipelineRunSummary, TradingPipeline
from src.portfolio.domain.ledger import Portfolio
from src.risk.domain.rules import KillSwitchRule, MaxOrderValueRule, MaxUnitSizeRule
from src.strategy.sma_crossover import SmaCrossOverStrategy


def _parse_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def run_csv_simulation(
    *,
    csv_path: Path,
    symbol: str,
    start: datetime,
    end: datetime,
    audit_dir: Path,
    initial_cash: Decimal = Decimal("100000"),
    short_window: int = 2,
    long_window: int = 5,
    units: Decimal = Decimal("10"),
    max_units: Decimal = Decimal("100"),
    max_order_value: Decimal = Decimal("25000"),
    timeframe: TimeResolution = TimeResolution.DAILY,
) -> PipelineRunSummary:
    strategy = SmaCrossOverStrategy(
        symbol=symbol,
        short_window=short_window,
        long_window=long_window,
        units=units,
    )
    portfolio = Portfolio({strategy.strategy_id: initial_cash})
    broker = FakeBroker(initial_cash=initial_cash)
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=audit_dir, flush_on_write=True))
    rules = (
        KillSwitchRule(engaged=False),
        MaxUnitSizeRule(max_units=max_units),
        MaxOrderValueRule(max_order_value=max_order_value),
    )

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strategy,),
        risk_rules=rules,
        broker=broker,
        portfolio=portfolio,
        auditor=auditor,
    ) as pipeline:
        return pipeline.run_historical([symbol], start, end, timeframe)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a deterministic CSV simulation pipeline.")
    parser.add_argument("--csv", required=True, type=Path, help="Path to OHLCV CSV file.")
    parser.add_argument("--symbol", required=True, help="Ticker symbol to trade.")
    parser.add_argument("--start", required=True, help="UTC ISO start datetime.")
    parser.add_argument("--end", required=True, help="UTC ISO end datetime.")
    parser.add_argument("--audit-dir", type=Path, default=Path("logs/audit"), help="Audit output directory.")
    parser.add_argument("--cash", type=Decimal, default=Decimal("100000"), help="Starting strategy cash.")
    args = parser.parse_args(argv)

    summary = run_csv_simulation(
        csv_path=args.csv,
        symbol=args.symbol,
        start=_parse_utc(args.start),
        end=_parse_utc(args.end),
        audit_dir=args.audit_dir,
        initial_cash=args.cash,
    )
    print(
        f"bars={summary.bars_processed} events={summary.events_dispatched} "
        f"equity={summary.portfolio_snapshot.equity} "
        f"reconciliation={type(summary.reconciliation_event).__name__ if summary.reconciliation_event else 'none'}"
    )
    return 0 if not summary.router_errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
