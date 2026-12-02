'''
tests/unit/test_architecture.py

System-wide Clean Architecture / DDD invariants:
1. Purity Rule across every bounded context's domain package (stdlib + core + own domain only).
2. Every canonical BaseEvent subclass serializes cleanly to RFC-8259 JSON via JsonLinesAuditor.
'''
import ast
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import uuid

import pytest

from src.audit import AuditorConfig, JsonLinesAuditor, serialize_event
from src.core.base_event import BaseEvent
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.execution.domain.enums import OrderSide, OrderType
from src.execution.domain.events import (
    FillEvent,
    OrderCanceledEvent,
    OrderRejectedEvent,
    OrderSubmittedEvent,
)
from src.execution.domain.fill import Fill
from src.portfolio.domain.events import (
    PortfolioUpdatedEvent,
    ReconciliationDriftEvent,
    ReconciliationPassedEvent,
)
from src.portfolio.domain.value import DriftDiscrepancy, FillSide
from src.risk.domain.events import RiskApprovedEvent, RiskRejectedEvent
from src.risk.domain.rules import KillSwitchRule, MaxUnitSizeRule
from src.risk.domain.value import RuleViolation
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent

_UTC = timezone.utc
_DOMAIN_CONTEXTS = ("data", "strategy", "risk", "execution", "portfolio")


def _imports_of(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return found


def _domain_files() -> list[tuple[str, Path]]:
    items: list[tuple[str, Path]] = []
    for ctx in _DOMAIN_CONTEXTS:
        for file_path in sorted((Path("src") / ctx / "domain").glob("*.py")):
            items.append((ctx, file_path))
    for file_path in sorted(Path("src/core").rglob("*.py")):
        items.append(("core", file_path))
    return items


@pytest.mark.parametrize(
    ("context", "path"),
    _domain_files(),
    ids=lambda val: str(val) if isinstance(val, Path) else val,
)
def test_domain_and_core_modules_import_only_pure_dependencies(context: str, path: Path) -> None:
    allowed = ("src.core",) if context == "core" else ("src.core", f"src.{context}.domain")
    if context == "risk" and path.name == "events.py":
        # Risk domain events wrap SignalEvent directly by charter design.
        allowed = allowed + ("src.strategy.domain",)
    if context == "risk" and path.name == "rules.py":
        allowed = allowed + ("src.strategy.domain",)

    disallowed: set[str] = set()
    for module in _imports_of(path):
        top = module.split(".")[0]
        if top in sys.stdlib_module_names or top == "__future__":
            continue
        if any(module == prefix or module.startswith(prefix + ".") for prefix in allowed):
            continue
        disallowed.add(module)

    assert not disallowed, f"{path} imports disallowed modules: {disallowed}"


def _all_canonical_events() -> list[BaseEvent]:
    now = datetime(2026, 12, 1, 14, 30, tzinfo=_UTC)
    signal_id = uuid.uuid4()
    order_id = uuid.uuid4()

    bar = MarketBar(
        symbol="AAPL",
        timestamp=now,
        resolution=TimeResolution.DAILY,
        open=Decimal("100.10"),
        high=Decimal("105.25"),
        low=Decimal("99.50"),
        close=Decimal("104.75"),
        volume=Decimal("1500"),
    )
    signal = SignalEvent(
        event_id=signal_id,
        created_at=now,
        symbol="AAPL",
        action=StrategyAction.BUY,
        units=Decimal("10"),
        confidence=Decimal("0.95"),
        strategy_name="sma_20_50",
        price=Decimal("104.75"),
    )
    fill = Fill(
        fill_id="fill-1",
        client_order_id=order_id,
        price=Decimal("104.80"),
        quantity=Decimal("10"),
        timestamp=now,
    )

    return [
        MarketBarEvent(bar=bar),
        signal,
        RiskApprovedEvent(signal=signal, rules_checked=(KillSwitchRule(False), MaxUnitSizeRule(Decimal("100")))),
        RiskRejectedEvent(
            signal=signal,
            violations=(RuleViolation(rule_name="max_unit_size_rule[5]", reason="too large"),),
        ),
        OrderSubmittedEvent(
            client_order_id=order_id,
            signal_id=signal_id,
            broker_order_id="brk-1",
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            order_type=OrderType.MARKET,
            strategy_name="sma_20_50",
        ),
        FillEvent(
            fill=fill,
            symbol="AAPL",
            side=OrderSide.BUY,
            strategy_name="sma_20_50",
            commission=Decimal("1.25"),
        ),
        OrderRejectedEvent(
            client_order_id=order_id,
            signal_id=signal_id,
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            strategy_name="sma_20_50",
            reason="insufficient buying power",
        ),
        OrderCanceledEvent(
            client_order_id=order_id,
            signal_id=signal_id,
            symbol="AAPL",
            side=OrderSide.BUY,
            filled_quantity=Decimal("4"),
            remaining_quantity=Decimal("6"),
            strategy_name="sma_20_50",
        ),
        PortfolioUpdatedEvent(
            fill_id="fill-1",
            symbol="AAPL",
            side=FillSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("104.80"),
            strategy_name="sma_20_50",
            strategy_cash=Decimal("8950.75"),
            strategy_quantity=Decimal("10"),
            net_quantity=Decimal("10"),
        ),
        ReconciliationPassedEvent(
            checked_at=now,
            broker_cash=Decimal("8950.75"),
            ledger_cash=Decimal("8950.75"),
            cash_delta=Decimal("0"),
            symbols_checked=1,
        ),
        ReconciliationDriftEvent(
            checked_at=now,
            broker_cash=Decimal("8950.75"),
            ledger_cash=Decimal("8950.75"),
            cash_delta=Decimal("0"),
            cash_tolerance=Decimal("0"),
            discrepancies=(
                DriftDiscrepancy(
                    symbol="AAPL",
                    virtual_quantity=Decimal("10"),
                    broker_quantity=Decimal("12"),
                    delta=Decimal("2"),
                ),
            ),
        ),
    ]


def test_every_domain_event_serializes_and_records_in_auditor(tmp_path: Path) -> None:
    events = _all_canonical_events()
    for event in events:
        parsed = json.loads(serialize_event(event))
        assert parsed["event_type"] == type(event).__name__
        assert parsed["event_id"] == str(event.event_id)

    router = EventRouter()
    config = AuditorConfig(output_dir=tmp_path, flush_on_write=True)
    with JsonLinesAuditor(config) as auditor:
        auditor.register_subscriptions(router)
        router.publish(*events)
        assert router.drain() == len(events)
        assert router._errors == []
        assert len(auditor.recent_events) == len(events)

    log_files = list(tmp_path.glob("audit_*.jsonl"))
    assert len(log_files) == 1
    lines = log_files[0].read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(events)
    assert [json.loads(line)["event_type"] for line in lines] == [type(e).__name__ for e in events]
