'''
tests/integration/test_main_pipeline.py

End-to-end integration tests across all 6 trading platform subsystems:
Market Data -> Strategy -> Risk -> Execution (FakeBroker) -> Portfolio & Reconciliation -> Audit.
'''
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

import pytest

from src.audit import AuditorConfig, JsonLinesAuditor
from src.data.adapters.csv_feed import CsvDataFeed
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.execution.adapters.fake_broker import FakeBroker
from src.execution.domain.enums import OrderStatus
from src.pipeline import TradingPipeline
from src.portfolio.domain.events import ReconciliationDriftEvent, ReconciliationPassedEvent
from src.portfolio.domain.ledger import Portfolio
from src.risk.domain.rules import KillSwitchRule, MaxOrderValueRule, MaxUnitSizeRule
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.value import StrategyOutput
from src.strategy.sma_crossover import SmaCrossOverStrategy

_UTC = timezone.utc
_HEADER = "symbol,timestamp,resolution,open,high,low,close,volume,vwap,trade_count\n"


def _write_csv(tmp_path: Path, rows: list[tuple[str, int, str]]) -> Path:
    lines = [_HEADER]
    for symbol, day, close in rows:
        ts = datetime(2026, 11, day, 14, 30, tzinfo=_UTC).isoformat()
        lines.append(f"{symbol},{ts},DAILY,{close},{close},{close},{close},1000,,\n")
    csv_path = tmp_path / "bars.csv"
    csv_path.write_text("".join(lines), encoding="utf-8")
    return csv_path


class _OpposingShortStrategy:
    '''Deterministic test strategy that shorts on the same breakout price as SMA cross-up.'''

    def __init__(self, symbol: str, trigger_close: Decimal, units: Decimal) -> None:
        self._symbol = symbol
        self._trigger = trigger_close
        self._units = units

    @property
    def strategy_id(self) -> str:
        return "short_on_spike"

    def on_warmup(self, historical_bars) -> None:
        pass

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        if bar.symbol != self._symbol or bar.close != self._trigger:
            return None
        return StrategyOutput(
            symbol=self._symbol,
            action=StrategyAction.SELL,
            units=self._units,
            confidence=Decimal("1"),
            strategy_name=self.strategy_id,
            price=bar.close,
        )


class _CrashingStrategy:
    @property
    def strategy_id(self) -> str:
        return "crashing_alpha"

    def on_warmup(self, historical_bars) -> None:
        pass

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        raise RuntimeError("NaN model weights")


def test_full_pipeline_buy_and_sell_round_trip_with_audit_and_reconciliation(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            ("AAPL", 1, "100"),
            ("AAPL", 2, "100"),
            ("AAPL", 3, "100"),  # Warmup ends here: short=100, long=100
            ("AAPL", 4, "110"),  # Cross up -> BUY 10 @ 110
            ("AAPL", 5, "115"),  # Still above -> no duplicate BUY
            ("AAPL", 6, "80"),   # Cross down -> SELL 10 @ 80
        ],
    )
    audit_dir = tmp_path / "audit"
    strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("10"))
    portfolio = Portfolio({strategy.strategy_id: Decimal("10000")})
    broker = FakeBroker(initial_cash=Decimal("10000"))
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=audit_dir, flush_on_write=True))
    rules = (
        KillSwitchRule(engaged=False),
        MaxUnitSizeRule(Decimal("50")),
        MaxOrderValueRule(Decimal("10000")),
    )

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strategy,),
        risk_rules=rules,
        broker=broker,
        portfolio=portfolio,
        auditor=auditor,
        emit_portfolio_updates=True,
    ) as pipeline:
        summary = pipeline.run_historical(
            ["AAPL"],
            datetime(2026, 11, 4, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 6, 23, 59, tzinfo=_UTC),
            warmup_start=datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            warmup_end=datetime(2026, 11, 3, 23, 59, tzinfo=_UTC),
        )

    assert summary.warmup_bars == 3
    assert summary.bars_processed == 3
    assert summary.router_errors == ()
    assert len(broker.submitted_order_ids) == 2

    # Bought 10 @ 110 (-1100), sold 10 @ 80 (+800) -> realized PnL = -300
    assert portfolio.strategy_quantity(strategy.strategy_id, "AAPL") == Decimal("0")
    assert portfolio.total_cash == Decimal("9700")
    assert portfolio.total_realized_pnl == Decimal("-300")
    assert portfolio.total_equity == Decimal("9700")
    assert isinstance(summary.reconciliation_event, ReconciliationPassedEvent)

    log_files = list(audit_dir.glob("audit_*.jsonl"))
    assert len(log_files) == 1
    recorded_types = [
        json.loads(line)["event_type"]
        for line in log_files[0].read_text(encoding="utf-8").splitlines()
    ]
    assert "MarketBarEvent" in recorded_types
    assert recorded_types.count("SignalEvent") == 2
    assert recorded_types.count("RiskApprovedEvent") == 2
    assert recorded_types.count("OrderSubmittedEvent") == 2
    assert recorded_types.count("FillEvent") == 2
    assert recorded_types.count("PortfolioUpdatedEvent") == 2
    assert recorded_types[-1] == "ReconciliationPassedEvent"


def test_pipeline_risk_rejection_prevents_order_submission(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [("AAPL", 1, "100"), ("AAPL", 2, "100"), ("AAPL", 3, "100"), ("AAPL", 4, "120")],
    )
    audit_dir = tmp_path / "audit"
    strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("10"))
    portfolio = Portfolio({strategy.strategy_id: Decimal("10000")})
    broker = FakeBroker(initial_cash=Decimal("10000"))
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=audit_dir, flush_on_write=True))

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strategy,),
        risk_rules=(KillSwitchRule(engaged=True), MaxUnitSizeRule(Decimal("5"))),
        broker=broker,
        portfolio=portfolio,
        auditor=auditor,
    ) as pipeline:
        summary = pipeline.run_historical(
            ["AAPL"],
            datetime(2026, 11, 4, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 4, 23, 59, tzinfo=_UTC),
            warmup_start=datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            warmup_end=datetime(2026, 11, 3, 23, 59, tzinfo=_UTC),
        )

    assert broker.submitted_order_ids == ()
    assert portfolio.total_cash == Decimal("10000")
    assert isinstance(summary.reconciliation_event, ReconciliationPassedEvent)

    lines = next(audit_dir.glob("audit_*.jsonl")).read_text(encoding="utf-8").splitlines()
    types = [json.loads(line)["event_type"] for line in lines]
    assert "RiskRejectedEvent" in types
    assert "OrderSubmittedEvent" not in types


def test_pipeline_warmup_never_emits_signals_or_orders(tmp_path: Path) -> None:
    # Crossover occurs INSIDE warmup window (day 4 jumps to 120)
    csv_path = _write_csv(
        tmp_path,
        [("AAPL", 1, "100"), ("AAPL", 2, "100"), ("AAPL", 3, "100"), ("AAPL", 4, "120")],
    )
    audit_dir = tmp_path / "audit"
    strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("10"))
    portfolio = Portfolio({strategy.strategy_id: Decimal("10000")})
    broker = FakeBroker(initial_cash=Decimal("10000"))
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=audit_dir, flush_on_write=True))

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strategy,),
        risk_rules=(MaxUnitSizeRule(Decimal("50")),),
        broker=broker,
        portfolio=portfolio,
        auditor=auditor,
    ) as pipeline:
        warmed = pipeline.warmup(
            ["AAPL"],
            datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 4, 23, 59, tzinfo=_UTC),
        )
        assert pipeline.router.drain() == 0

    assert warmed == 4
    assert broker.submitted_order_ids == ()
    assert portfolio.total_cash == Decimal("10000")
    assert next(audit_dir.glob("audit_*.jsonl")).read_text(encoding="utf-8") == ""


def test_pipeline_opposing_strategies_on_shared_account_reconcile_cleanly(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [("AAPL", 1, "100"), ("AAPL", 2, "100"), ("AAPL", 3, "100"), ("AAPL", 4, "120")],
    )
    strat_long = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("10"))
    strat_short = _OpposingShortStrategy("AAPL", Decimal("120"), Decimal("10"))
    portfolio = Portfolio(
        {strat_long.strategy_id: Decimal("10000"), strat_short.strategy_id: Decimal("10000")}
    )
    broker = FakeBroker(initial_cash=Decimal("20000"))

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strat_long, strat_short),
        risk_rules=(MaxUnitSizeRule(Decimal("50")),),
        broker=broker,
        portfolio=portfolio,
    ) as pipeline:
        summary = pipeline.run_historical(
            ["AAPL"],
            datetime(2026, 11, 4, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 4, 23, 59, tzinfo=_UTC),
            warmup_start=datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            warmup_end=datetime(2026, 11, 3, 23, 59, tzinfo=_UTC),
        )

    assert portfolio.strategy_quantity(strat_long.strategy_id, "AAPL") == Decimal("10")
    assert portfolio.strategy_quantity(strat_short.strategy_id, "AAPL") == Decimal("-10")
    assert portfolio.net_quantity("AAPL") == Decimal("0")
    assert broker.positions["AAPL"] == Decimal("0")
    assert isinstance(summary.reconciliation_event, ReconciliationPassedEvent)


def test_pipeline_partial_fill_sync_and_broker_drift_detection(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [("AAPL", 1, "100"), ("AAPL", 2, "100"), ("AAPL", 3, "100"), ("AAPL", 4, "120")],
    )
    audit_dir = tmp_path / "audit"
    strategy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("10"))
    portfolio = Portfolio({strategy.strategy_id: Decimal("10000")})
    broker = FakeBroker(
        initial_cash=Decimal("10000"),
        fill_mode="partial",
        partial_ratios=(Decimal("0.4"), Decimal("0.6")),
    )
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=audit_dir, flush_on_write=True))

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(strategy,),
        risk_rules=(MaxUnitSizeRule(Decimal("50")),),
        broker=broker,
        portfolio=portfolio,
        auditor=auditor,
    ) as pipeline:
        pipeline.run_historical(
            ["AAPL"],
            datetime(2026, 11, 4, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 4, 23, 59, tzinfo=_UTC),
            warmup_start=datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            warmup_end=datetime(2026, 11, 3, 23, 59, tzinfo=_UTC),
        )
        assert portfolio.strategy_quantity(strategy.strategy_id, "AAPL") == Decimal("4")

        cid = broker.submitted_order_ids[0]
        broker.add_fill(cid, Decimal("6"), Decimal("120"))
        status = pipeline.execution_manager.sync_order(cid)
        pipeline.router.drain()

        assert status == OrderStatus.FILLED
        assert portfolio.strategy_quantity(strategy.strategy_id, "AAPL") == Decimal("10")
        assert isinstance(pipeline.reconcile(), ReconciliationPassedEvent)

        # Simulate out-of-band external broker change -> ReconciliationDriftEvent must fire.
        broker._positions["AAPL"] += Decimal("3")
        drift = pipeline.reconcile()
        assert isinstance(drift, ReconciliationDriftEvent)
        assert drift.discrepancies[0].delta == Decimal("3")

    lines = next(audit_dir.glob("audit_*.jsonl")).read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["event_type"] == "ReconciliationDriftEvent"


def test_pipeline_bulkhead_isolates_crashing_strategy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = _write_csv(
        tmp_path,
        [("AAPL", 1, "100"), ("AAPL", 2, "100"), ("AAPL", 3, "100"), ("AAPL", 4, "120")],
    )
    healthy = SmaCrossOverStrategy("AAPL", short_window=2, long_window=3, units=Decimal("5"))
    portfolio = Portfolio({healthy.strategy_id: Decimal("10000")})
    broker = FakeBroker(initial_cash=Decimal("10000"))

    with TradingPipeline(
        data_provider=CsvDataFeed(csv_path),
        strategies=(_CrashingStrategy(), healthy),
        risk_rules=(MaxUnitSizeRule(Decimal("50")),),
        broker=broker,
        portfolio=portfolio,
    ) as pipeline:
        summary = pipeline.run_historical(
            ["AAPL"],
            datetime(2026, 11, 4, 0, 0, tzinfo=_UTC),
            datetime(2026, 11, 4, 23, 59, tzinfo=_UTC),
            warmup_start=datetime(2026, 11, 1, 0, 0, tzinfo=_UTC),
            warmup_end=datetime(2026, 11, 3, 23, 59, tzinfo=_UTC),
        )

    assert "crashing_alpha" in capsys.readouterr().err
    assert summary.router_errors == ()
    assert portfolio.strategy_quantity(healthy.strategy_id, "AAPL") == Decimal("5")
