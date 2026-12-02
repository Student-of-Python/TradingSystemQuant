from dataclasses import dataclass

from src.core.base_event import BaseEvent
from src.core.router import EventRouter


@dataclass(frozen=True)
class ChildEvent(BaseEvent):
    value: int


@dataclass(frozen=True)
class OtherEvent(BaseEvent):
    label: str


def test_router_dispatches_fifo_and_drains_cascades() -> None:
    router = EventRouter()
    seen: list[int | str] = []

    def on_child(event: ChildEvent) -> None:
        seen.append(event.value)
        if event.value == 1:
            router.publish(OtherEvent(label="cascaded"))

    router.subscribe(ChildEvent, on_child)
    router.subscribe(OtherEvent, lambda e: seen.append(e.label))

    router.publish(ChildEvent(value=1), ChildEvent(value=2))
    processed = router.drain()

    assert processed == 3
    assert seen == [1, 2, "cascaded"]


def test_router_polymorphic_mro_and_deduplication() -> None:
    router = EventRouter()
    calls: list[str] = []

    def shared_handler(event: BaseEvent) -> None:
        calls.append(f"shared:{type(event).__name__}")

    def child_handler(event: ChildEvent) -> None:
        calls.append(f"child:{event.value}")

    router.subscribe(ChildEvent, child_handler)
    router.subscribe(ChildEvent, child_handler)
    router.subscribe([BaseEvent, ChildEvent], shared_handler)

    router.publish(ChildEvent(value=10))
    router.drain()

    assert calls == ["child:10", "shared:ChildEvent"]


def test_router_bulkhead_isolates_handler_failures() -> None:
    router = EventRouter()
    received: list[int] = []

    def broken(event: ChildEvent) -> None:
        raise ValueError("boom")

    router.subscribe(ChildEvent, broken)
    router.subscribe(ChildEvent, lambda e: received.append(e.value))

    router.publish(ChildEvent(value=42))
    router.drain()

    assert received == [42]
    assert len(router._errors) == 1
    assert isinstance(router._errors[0], ValueError)


def test_router_drain_respects_max_iteration_and_empty_queue() -> None:
    router = EventRouter()
    assert router.drain() == 0

    router.subscribe(ChildEvent, lambda e: router.publish(ChildEvent(value=e.value + 1)))
    router.publish(ChildEvent(value=1))

    assert router.drain(max_iteration=5) == 5
