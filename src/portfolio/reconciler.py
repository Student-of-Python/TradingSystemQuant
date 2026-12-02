'''
src/portfolio/reconciler.py
'''
from decimal import Decimal

from src.core.router import EventRouter
from src.portfolio.domain.events import ReconciliationDriftEvent, ReconciliationPassedEvent
from src.portfolio.domain.ledger import Portfolio
from src.portfolio.domain.value import (
    BrokerAccountSnapshot,
    DriftDiscrepancy,
    check_finite_decimal,
)
from src.portfolio.protocol import BrokerAccountPort

_ZERO = Decimal("0")


class PortfolioReconciler:
    '''Reconciles virtual portfolio ledgers against physical broker cash and positions.'''

    def __init__(
        self,
        portfolio: Portfolio,
        broker_port: BrokerAccountPort | None = None,
        *,
        cash_tolerance: Decimal = _ZERO,
        router: EventRouter | None = None,
    ) -> None:
        check_finite_decimal(cash_tolerance, "cash_tolerance")
        self._portfolio = portfolio
        self._broker_port = broker_port
        self._cash_tolerance = cash_tolerance
        self._router = router

    def attach_router(self, router: EventRouter) -> None:
        if self._router is router:
            return
        if self._router is not None:
            raise RuntimeError("PortfolioReconciler is already attached to a different EventRouter.")
        self._router = router

    def reconcile(
        self,
        broker_snapshot: BrokerAccountSnapshot | None = None,
    ) -> ReconciliationPassedEvent | ReconciliationDriftEvent:
        '''Compares virtual net quantities and cash to the physical broker snapshot.'''
        snap = broker_snapshot
        if snap is None:
            if self._broker_port is None:
                raise RuntimeError("No broker_snapshot provided and no BrokerAccountPort configured.")
            snap = self._broker_port.get_account_snapshot()

        portfolio_snap = self._portfolio.snapshot()
        symbols = sorted(set(portfolio_snap.net_positions) | set(snap.positions))

        discrepancies: list[DriftDiscrepancy] = []
        for symbol in symbols:
            net_pos = portfolio_snap.net_positions.get(symbol)
            virtual_qty = net_pos.quantity if net_pos is not None else _ZERO
            broker_qty = snap.positions.get(symbol, _ZERO)
            delta = broker_qty - virtual_qty
            if delta != _ZERO:
                discrepancies.append(
                    DriftDiscrepancy(
                        symbol=symbol,
                        virtual_quantity=virtual_qty,
                        broker_quantity=broker_qty,
                        delta=delta,
                    )
                )

        cash_delta = snap.cash - portfolio_snap.cash
        if discrepancies or abs(cash_delta) > self._cash_tolerance:
            event: ReconciliationPassedEvent | ReconciliationDriftEvent = ReconciliationDriftEvent(
                checked_at=snap.timestamp,
                broker_cash=snap.cash,
                ledger_cash=portfolio_snap.cash,
                cash_delta=cash_delta,
                cash_tolerance=self._cash_tolerance,
                discrepancies=tuple(discrepancies),
            )
        else:
            event = ReconciliationPassedEvent(
                checked_at=snap.timestamp,
                broker_cash=snap.cash,
                ledger_cash=portfolio_snap.cash,
                cash_delta=cash_delta,
                symbols_checked=len(symbols),
            )

        if self._router is not None:
            self._router.publish(event)
        return event
