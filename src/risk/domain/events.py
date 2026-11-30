"""Events emitted after risk evaluation.

Events only record what already happened. They do not validate anything:
``RiskManager`` guarantees the invariants (an approval lists at least one
checked rule, a rejection carries at least one violation).
"""

from dataclasses import dataclass

from src.core import BaseEvent
from src.risk.domain.value import RuleViolation
from src.strategy.domain.events import SignalEvent


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskApprovedEvent(BaseEvent):
    """Represent a signal that passed every configured risk rule.

    Attributes:
        signal: The approved strategy signal.
        rules_checked: Names of the rules that were evaluated, in evaluation order.
    """

    signal: SignalEvent
    rules_checked: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskRejectedEvent(BaseEvent):
    """Represent a signal rejected by one or more risk-rule violations.

    Attributes:
        signal: The rejected strategy signal.
        violations: Every violation found, in rule evaluation order.
    """

    signal: SignalEvent
    violations: tuple[RuleViolation, ...]
