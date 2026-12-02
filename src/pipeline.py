'''
src/pipeline.py

Main event-driven trading pipeline composition root connecting:
MarketData -> Strategy -> Risk -> Execution/OMS -> Portfolio & Reconciliation -> Audit.
'''
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from types import TracebackType
from typing import Self

from src.audit.protocol import EventAuditor
from src.core.protocols import Lifecycle
from src.core.router import EventRouter
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar
from src.data.feed import MarketDataProvider
from src.data.manager import DataManager
from src.execution.adapters.fake_broker import FakeBroker
from src.execution.manager import ExecutionManager
from src.execution.ports import BrokerPort
from src.portfolio.domain.events import ReconciliationDriftEvent, ReconciliationPassedEvent
from src.portfolio.domain.ledger import Portfolio
from src.portfolio.domain.value import BrokerAccountSnapshot, PortfolioSnapshot
from src.portfolio.manager import PortfolioManager
from src.portfolio.protocol import BrokerAccountPort
from src.portfolio.reconciler import PortfolioReconciler
from src.risk.domain.rules import RiskRule
from src.risk.manager import RiskManager
from src.strategy.base import Strategy
from src.strategy.manager import StrategyManager


class FakeBrokerAccountAdapter(BrokerAccountPort):
    '''Exposes FakeBroker physical cash and net positions as a BrokerAccountSnapshot.'''

    def __init__(
        self,
        broker: FakeBroker,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._broker = broker
        self._clock = clock if clock is not None else (lambda: datetime.now(timezone.utc))

    def get_account_snapshot(self) -> BrokerAccountSnapshot:
        return BrokerAccountSnapshot(
            cash=self._broker.cash,
            positions=dict(self._broker.positions),
            timestamp=self._clock().astimezone(timezone.utc),
        )


@dataclass(frozen=True, kw_only=True)
class PipelineRunSummary:
    '''Deterministic summary of a completed pipeline simulation run.'''

    warmup_bars: int
    bars_processed: int
    events_dispatched: int
    portfolio_snapshot: PortfolioSnapshot
    reconciliation_event: ReconciliationPassedEvent | ReconciliationDriftEvent | None
    router_errors: tuple[Exception, ...]


class TradingPipeline(Lifecycle):
    '''Composition root wiring all trading platform subsystems via EventRouter.'''

    def __init__(
        self,
        *,
        data_provider: MarketDataProvider,
        strategies: Sequence[Strategy],
        risk_rules: Sequence[RiskRule],
        broker: BrokerPort,
        portfolio: Portfolio,
        auditor: EventAuditor | None = None,
        broker_account_port: BrokerAccountPort | None = None,
        cash_tolerance: Decimal = Decimal("0"),
        default_commission: Decimal = Decimal("0"),
        emit_portfolio_updates: bool = False,
        router: EventRouter | None = None,
    ) -> None:
        self._router = router if router is not None else EventRouter()
        self._auditor = auditor
        self._data_manager = DataManager(data_provider, self._router)
        self._strategy_manager = StrategyManager(strategies)
        self._risk_manager = RiskManager(risk_rules)
        self._execution_manager = ExecutionManager(
            broker,
            portfolio_reader=portfolio,
            default_commission=default_commission,
        )
        self._portfolio_manager = PortfolioManager(
            portfolio,
            emit_updates=emit_portfolio_updates,
        )

        if broker_account_port is None and isinstance(broker, FakeBroker):
            broker_account_port = FakeBrokerAccountAdapter(broker, clock=broker._clock)
        self._broker_account_port = broker_account_port
        self._reconciler = PortfolioReconciler(
            portfolio,
            broker_account_port,
            cash_tolerance=cash_tolerance,
            router=self._router,
        )

        # Register Auditor first so every emitted event is recorded regardless of downstream handlers.
        if self._auditor is not None:
            self._auditor.register_subscriptions(self._router)
        self._strategy_manager.register_subscriptions(self._router)
        self._risk_manager.register_subscriptions(self._router)
        self._execution_manager.register_subscriptions(self._router)
        self._portfolio_manager.register_subscriptions(self._router)

    @property
    def router(self) -> EventRouter:
        return self._router

    @property
    def portfolio(self) -> Portfolio:
        return self._portfolio_manager.portfolio

    @property
    def execution_manager(self) -> ExecutionManager:
        return self._execution_manager

    @property
    def auditor(self) -> EventAuditor | None:
        return self._auditor

    def start(self) -> None:
        if self._auditor is not None:
            self._auditor.start()

    def stop(self) -> None:
        if self._auditor is not None:
            self._auditor.stop()

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()

    def warmup(
        self,
        symbols: Sequence[str],
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
    ) -> int:
        '''Synchronously warms strategies without publishing live events onto the router.'''
        bars = self._data_manager.load_bars(symbols, start, end, timeframe)
        self._strategy_manager.warmup(bars)
        return len(bars)

    def process_bar(self, bar: MarketBar, *, max_drain_iterations: int = 10_000) -> int:
        '''Publishes one MarketBar onto the router and drains all resulting downstream events.'''
        self._data_manager.publish_bars((bar,))
        return self._router.drain(max_iteration=max_drain_iterations)

    def reconcile(
        self,
        broker_snapshot: BrokerAccountSnapshot | None = None,
        *,
        max_drain_iterations: int = 1000,
    ) -> ReconciliationPassedEvent | ReconciliationDriftEvent:
        '''Runs virtual-vs-broker reconciliation and drains the resulting audit/drift event.'''
        event = self._reconciler.reconcile(broker_snapshot)
        self._router.drain(max_iteration=max_drain_iterations)
        return event

    def run_historical(
        self,
        symbols: Sequence[str],
        start: datetime,
        end: datetime,
        timeframe: TimeResolution = TimeResolution.DAILY,
        *,
        warmup_start: datetime | None = None,
        warmup_end: datetime | None = None,
        reconcile_at_end: bool = True,
        max_drain_iterations: int = 10_000,
    ) -> PipelineRunSummary:
        '''Runs an optional warmup phase followed by deterministic bar-by-bar simulation.'''
        warmup_count = 0
        if warmup_start is not None and warmup_end is not None:
            warmup_count = self.warmup(symbols, warmup_start, warmup_end, timeframe)

        bars = self._data_manager.load_bars(symbols, start, end, timeframe)
        dispatched = 0
        for bar in bars:
            dispatched += self.process_bar(bar, max_drain_iterations=max_drain_iterations)

        reconciliation_event: ReconciliationPassedEvent | ReconciliationDriftEvent | None = None
        if reconcile_at_end and self._broker_account_port is not None:
            reconciliation_event = self.reconcile()
            dispatched += 1

        return PipelineRunSummary(
            warmup_bars=warmup_count,
            bars_processed=len(bars),
            events_dispatched=dispatched,
            portfolio_snapshot=self.portfolio.snapshot(),
            reconciliation_event=reconciliation_event,
            router_errors=tuple(self._router._errors),
        )
