"""
Coordinate risk-rule evaluation and publish risk decisions.
"""

from collections.abc import Iterable

from src.core.protocols import Subscribable
from src.core.router import EventRouter
from src.risk.domain.events import RiskApprovedEvent, RiskRejectedEvent
from src.risk.domain.rules import RiskRule
from src.risk.domain.value import RuleViolation
from src.strategy.domain.events import SignalEvent


class RiskManager(Subscribable):
    """Evaluate incoming strategy signals against a configured set of risk rules."""

    def __init__(self, rules: Iterable[RiskRule]) -> None:
        """Create a manager after validating its rules.

        Args:
            rules: The risk rules to apply to each incoming signal, in
                evaluation order.

        Raises:
            ValueError: If no rules are supplied or rule names are duplicated.
            TypeError: If a supplied object is not a valid risk rule.
        """
        self._rules: dict[str, RiskRule] = self._validate(rules)
        self._router: EventRouter | None = None

    @staticmethod
    def _validate(rules: Iterable[RiskRule]) -> dict[str, RiskRule]:
        """Validate untrusted rules once and index them by name.

        This is the single place runtime type checking happens. A duplicate
        name raises instead of being dropped silently: dropping could discard
        an engaged ``KillSwitchRule`` in favour of a disengaged one.

        Args:
            rules: The candidate rules, in evaluation order.

        Returns:
            The rules keyed by name. Dicts keep insertion order, so evaluation
            order (e.g. kill switch first) is preserved.

        Raises:
            ValueError: If no rules are supplied or a name appears twice.
            TypeError: If a rule lacks a non-empty string ``name`` or a
                callable ``evaluate``.
        """
        candidates = tuple(rules)

        if not candidates:
            raise ValueError(f"RiskManager needs at least one rule, got {candidates}.")

        by_name: dict[str, RiskRule] = {}

        for i, rule in enumerate(candidates):
            where = f"rules[{i}] ({type(rule).__name__})"
            name: object = getattr(rule, "name", None)

            if not isinstance(name, str) or not name.strip():
                raise TypeError(
                    f"{where} must have a non-empty string 'name', got {name!r}."
                )
            if not callable(getattr(rule, "evaluate", None)):
                raise TypeError(f"{where} must have a callable 'evaluate'.")
            if name in by_name:
                raise ValueError(f"Duplicate rule name {name!r} at rules[{i}].")

            by_name[name] = rule

        return by_name

    def register_subscriptions(self, router: EventRouter) -> None:
        """Subscribe to signal events on an event router.

        Registering with the same router more than once is harmless. Registering
        with a different router after the first registration is rejected.

        Args:
            router: The event router that will deliver strategy signals.

        Raises:
            RuntimeError: If this manager is already registered with another router.
        """
        if self._router is router:
            return
        if self._router is not None:
            raise RuntimeError(
                f"RiskManager is already registered with a different router, currently subscribed to {self._router}."
            )

        self._router = router

        router.subscribe(SignalEvent, self._on_signal)

    def decide(self, signal: SignalEvent) -> RiskApprovedEvent | RiskRejectedEvent:
        """Evaluate a signal and return an approval or a rejection event.

        Every rule is evaluated independently. An exception raised by a rule is
        recorded as a violation, so one faulty rule can neither block the
        remaining rules nor let the signal through. The manager is the only
        place a ``RuleViolation`` is built, using the rule's registered name.

        Args:
            signal: The strategy signal to evaluate.

        Returns:
            A rejection containing all violations, or an approval naming every
            rule that was checked.
        """
        violations: list[RuleViolation] = []

        for name, rule in self._rules.items():
            try:
                reason = rule.evaluate(signal)
            except Exception as error:  # noqa: BLE001 - a crashing rule must reject, never escape
                reason = f"Rule raised {type(error).__name__}: {error}"

            if reason is not None:
                violations.append(RuleViolation(rule_name=name, reason=reason))

        if violations:
            return RiskRejectedEvent(signal=signal, violations=tuple(violations))

        return RiskApprovedEvent(signal=signal, rules_checked=tuple(self._rules))

    def _on_signal(self, signal: SignalEvent) -> None:
        """Publish the decision for a received strategy signal."""
        router = self._router

        if router is None:
            raise RuntimeError(
                "RiskManager._on_signal called before register_subscriptions()."
            )

        router.publish(self.decide(signal))
