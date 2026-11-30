"""Risk rules that validate strategy signals before execution.

Design note ("castle and moat"): rules trust their type hints. Untrusted input
is checked once, at the boundary, in ``RiskManager._validate``. Rules still
guard *business* invariants (a limit must be finite and positive) because a type
hint cannot express them.
"""

from abc import abstractmethod
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from src.strategy.domain.events import SignalEvent


class RiskRuleType(StrEnum):
    """Enumerate the types of risk rules.

    Rule names are built from these values, so renaming a rule happens in one
    place and logs/violations can be grouped by type.
    """

    MAX_ORDER_VALUE = "max_order_value_rule"
    MAX_UNIT_SIZE = "max_unit_size_rule"
    KILL_SWITCH = "kill_switch_rule"


class RiskRule(Protocol):
    """Structural interface implemented by every risk rule.

    A rule only decides *whether* a signal passes and *why not*. It never builds
    a ``RuleViolation``. ``RiskManager`` does that, labelling the reason with the
    rule's name so a rule cannot mislabel itself.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Return the unique, stable name used to identify the rule."""
        ...

    @abstractmethod
    def evaluate(self, signal: SignalEvent) -> str | None:
        """Return a rejection reason when the signal fails this rule, else ``None``."""
        ...


class MaxOrderValueRule(RiskRule):
    """Reject orders whose notional value exceeds a configured maximum."""

    @property
    def name(self) -> str:
        """Return the rule name including the configured value limit."""
        return f"{RiskRuleType.MAX_ORDER_VALUE}[{self._max_order_value}]"

    def __init__(self, max_order_value: Decimal) -> None:
        """Configure the maximum value permitted for an order.

        Args:
            max_order_value: The greatest allowed product of units and price.

        Raises:
            ValueError: If the value is non-finite or not positive.
        """
        if not max_order_value.is_finite():
            raise ValueError(
                f"{RiskRuleType.MAX_ORDER_VALUE} must be a finite number, got {max_order_value}."
            )
        if max_order_value <= 0:
            raise ValueError(
                f"{RiskRuleType.MAX_ORDER_VALUE} must be greater than 0, got {max_order_value}."
            )

        self._max_order_value = max_order_value

    def evaluate(self, signal: SignalEvent) -> str | None:
        """Return a reason when the signal's order value is too large.

        Args:
            signal: The strategy signal whose order value should be checked.

        Returns:
            A reason when the order exceeds the configured maximum; otherwise
            ``None``.
        """
        order_value = signal.units * signal.price

        if order_value > self._max_order_value:
            return f"An order with a value of {order_value} exceeds the order value limit of {self._max_order_value}."


class MaxUnitSizeRule(RiskRule):
    """Reject orders containing more units than a configured maximum."""

    @property
    def name(self) -> str:
        """Return the rule name including the configured unit limit."""
        return f"{RiskRuleType.MAX_UNIT_SIZE}[{self._max_units}]"

    def __init__(self, max_units: Decimal) -> None:
        """Configure the maximum number of units permitted in an order.

        Args:
            max_units: The greatest number of units an order may contain.

        Raises:
            ValueError: If the value is non-finite or not positive.
        """
        if not max_units.is_finite():
            raise ValueError(
                f"{RiskRuleType.MAX_UNIT_SIZE} must be a finite number, got {max_units}."
            )
        if max_units <= 0:
            raise ValueError(
                f"{RiskRuleType.MAX_UNIT_SIZE} must be greater than 0, got {max_units}."
            )

        self._max_units = max_units

    def evaluate(self, signal: SignalEvent) -> str | None:
        """Return a reason when a signal contains too many units.

        Args:
            signal: The strategy signal whose unit count should be checked.

        Returns:
            A reason when the unit count is non-finite or exceeds the limit;
            otherwise ``None``.
        """
        units = signal.units

        if not units.is_finite():
            return f"units must be finite, got {units!r}."
        if units > self._max_units:
            return f"{units} units exceeds the limit of {self._max_units}."


class KillSwitchRule(RiskRule):
    """Reject every signal while the kill switch is engaged.

    The switch is mutable on purpose: operators must be able to engage it
    immediately, without rebuilding the ``RiskManager``. The state is not part
    of the rule's identity, so ``name`` stays the same either way.
    """

    @property
    def name(self) -> str:
        """Return the stable name of the kill-switch rule."""
        return f"{RiskRuleType.KILL_SWITCH}"

    @property
    def engaged(self) -> bool:
        """Return whether the kill switch is currently blocking signals."""
        return self._engaged

    def __init__(self, engaged: bool) -> None:
        """Configure whether the kill switch starts active.

        Args:
            engaged: Whether the kill switch should block signals.

        Raises:
            TypeError: If ``engaged`` is not a boolean.
        """
        # A falsy non-bool (0, None, "") would silently turn a safety control off.
        if not isinstance(engaged, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError(f"engaged must be a bool, got {type(engaged).__name__}.")

        self._engaged = engaged

    def engage(self) -> None:
        """Start rejecting every signal. Safe to call when already engaged."""
        self._engaged = True

    def disengage(self) -> None:
        """Resume normal rule evaluation. Safe to call when already disengaged."""
        self._engaged = False

    def evaluate(self, signal: SignalEvent) -> str | None:
        """Return a reason when the kill switch is engaged.

        Args:
            signal: The strategy signal to approve or block. It is unused
                because the switch state alone determines the result.

        Returns:
            A reason when the switch is engaged; otherwise ``None``.
        """
        if self._engaged:
            return "kill switch engaged."
