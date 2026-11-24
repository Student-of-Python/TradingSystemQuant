"""Value objects used by the risk domain."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleViolation:
    """Describe why a risk rule rejected a strategy signal.

    Only ``RiskManager.decide`` builds these, from a rule name it has already
    validated, so the fields are trusted and not re-checked here.
    """

    rule_name: str
    reason: str
