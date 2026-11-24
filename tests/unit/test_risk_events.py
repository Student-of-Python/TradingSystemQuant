'''
tests/unit/test_risk_events.py

Events are plain records of what already happened. RiskManager guarantees their
invariants, so these tests cover storage, immutability and BaseEvent behaviour
rather than input validation.
'''

from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from src.core.base_event import BaseEvent
from src.risk.domain.events import RiskApprovedEvent, RiskRejectedEvent
from src.risk.domain.value import RuleViolation
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.events import SignalEvent


def make_signal() -> SignalEvent:
    return SignalEvent(
        symbol="AAPL",
        action=StrategyAction.BUY,
        units=Decimal("10"),
        confidence=Decimal("0.8"),
        strategy_name="test_strategy",
        price=Decimal("150.00")
    )

RULE_NAME = "max_unit_size_rule[100]"
OTHER_RULE_NAME = "kill_switch_rule"
VIOLATION = RuleViolation(rule_name="some_rule", reason="some reason")
OTHER_VIOLATION = RuleViolation(rule_name="other_rule", reason="other reason")

def approved(**overrides: object) -> RiskApprovedEvent:
    kwargs: dict[str, object] = {"signal": make_signal(), "rules_checked": (RULE_NAME,)}
    kwargs.update(overrides)
    return RiskApprovedEvent(**kwargs)  # pyright: ignore[reportArgumentType]

def rejected(**overrides: object) -> RiskRejectedEvent:
    kwargs: dict[str, object] = {"signal": make_signal(), "violations": (VIOLATION,)}
    kwargs.update(overrides)
    return RiskRejectedEvent(**kwargs)  # pyright: ignore[reportArgumentType]

class TestRiskApprovedEvent:
    def test_carries_signal_and_rule_names(self):
        signal = make_signal()
        event = RiskApprovedEvent(signal=signal, rules_checked=(RULE_NAME, OTHER_RULE_NAME))

        assert event.signal is signal
        assert event.rules_checked == (RULE_NAME, OTHER_RULE_NAME)

    def test_keeps_rule_order(self):
        event = approved(rules_checked=(OTHER_RULE_NAME, RULE_NAME))

        assert event.rules_checked == (OTHER_RULE_NAME, RULE_NAME)

    def test_is_a_base_event(self):
        assert isinstance(approved(), BaseEvent)

    def test_is_keyword_only(self):
        with pytest.raises(TypeError):
            RiskApprovedEvent(make_signal(), (RULE_NAME,)) # type: ignore[misc]

    @pytest.mark.parametrize("field", ["signal", "rules_checked"])
    def test_fields_cannot_be_changed(self, field: str):
        event = approved()

        with pytest.raises(FrozenInstanceError):
            setattr(event, field, None)

class TestRiskRejectedEvent:
    def test_carries_signal_and_violations(self):
        signal = make_signal()
        event = RiskRejectedEvent(signal=signal, violations=(VIOLATION, OTHER_VIOLATION))

        assert event.signal is signal
        assert event.violations == (VIOLATION, OTHER_VIOLATION)

    def test_keeps_duplicate_violations(self):
        assert rejected(violations=(VIOLATION, VIOLATION)).violations == (VIOLATION, VIOLATION)

    def test_is_a_base_event(self):
        assert isinstance(rejected(), BaseEvent)

    def test_is_keyword_only(self):
        with pytest.raises(TypeError):
            RiskRejectedEvent(make_signal(), (VIOLATION,))  # type: ignore[misc]

    @pytest.mark.parametrize("field", ["signal", "violations"])
    def test_fields_cannot_be_changed(self, field: str):
        event = rejected()

        with pytest.raises(FrozenInstanceError):
            setattr(event, field, None)

@pytest.mark.parametrize("make", [approved, rejected], ids=["approved", "rejected"])
class TestCommonEventBehavior:
    def test_every_event_gets_a_unique_id(self, make: Callable[..., BaseEvent]):
        signal = make_signal()

        assert make(signal=signal).event_tag != make(signal=signal).event_tag

    def test_event_tag_starts_with_the_class_name(self, make: Callable[..., BaseEvent]):
        event = make()

        assert event.event_tag.startswith(f"{type(event).__name__}_")

    def test_created_at_is_now_in_utc(self, make: Callable[..., BaseEvent]):
        before = datetime.now(timezone.utc)
        event = make()
        after = datetime.now(timezone.utc)

        assert event.created_at.tzinfo is not None
        assert before - timedelta(milliseconds=2) <= event.created_at <= after + timedelta(milliseconds=2)

    def test_events_with_the_same_contents_are_still_different_events(self, make: Callable[..., BaseEvent]):
        signal = make_signal()

        assert make(signal=signal) != make(signal=signal)

def test_approval_and_rejection_are_different_types():
    assert not isinstance(approved(), RiskRejectedEvent)
    assert not isinstance(rejected(), RiskApprovedEvent)

@pytest.mark.parametrize("missing", ["signal", "rules_checked"])
def test_approval_fields_are_required(missing: str):
    kwargs: dict[str, object] = {"signal": make_signal(), "rules_checked": (RULE_NAME,)}
    del kwargs[missing]

    with pytest.raises(TypeError):
        RiskApprovedEvent(**kwargs)  # pyright: ignore[reportArgumentType]

def test_rejection_keeps_the_same_violation_objects():
    event = rejected(violations=(VIOLATION, OTHER_VIOLATION))

    assert event.violations[0] is VIOLATION
    assert event.violations[1] is OTHER_VIOLATION

@pytest.mark.parametrize("missing", ["signal", "violations"])
def test_rejection_fields_are_required(missing: str):
    kwargs: dict[str, object] = {"signal": make_signal(), "violations": (VIOLATION,)}
    del kwargs[missing]

    with pytest.raises(TypeError):
        RiskRejectedEvent(**kwargs) # pyright: ignore[reportArgumentType]

@pytest.mark.parametrize("make", [approved, rejected], ids=["approved", "rejected"])
def test_new_attributes_cannot_be_added(make: Callable[..., BaseEvent]):
    event = make()

    with pytest.raises((FrozenInstanceError, AttributeError)):
        event.extra = "x" # pyright: ignore[reportAttributeAccessIssue]

@pytest.mark.parametrize("make", [approved, rejected], ids=["approved", "rejected"])
def test_the_carried_signal_is_unchanged(make: Callable[..., RiskApprovedEvent | RiskRejectedEvent]):
    signal = make_signal()
    before = (signal.symbol, signal.action, signal.units, signal.confidence, signal.strategy_name, signal.event_tag)

    carried = make(signal=signal).signal

    after = (carried.symbol, carried.action, carried.units, carried.confidence, carried.strategy_name, carried.event_tag)
    assert after == before
