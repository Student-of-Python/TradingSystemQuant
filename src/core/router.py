'''
src/core/router.py
#TODO: Make test cases
#TODO: Make error manager
'''
from typing import Callable, Iterable, overload
from collections import defaultdict, deque
from .base_event import BaseEvent


class EventRouter:
    def __init__(self):
        self._queue: deque[BaseEvent] = deque()
        self._registry: defaultdict[type[BaseEvent], dict[Callable, None]] = defaultdict(dict)
        self._errors = [] #Temp for now

    @overload
    def subscribe[T: BaseEvent](self, event: type[T], contact: Callable[[T], None]) -> None:
        ...

    @overload
    def subscribe[T: BaseEvent](self, event: Iterable[type[T]], contact: Callable[[T], None]) -> None:
        ...

    def subscribe[T: BaseEvent](self, event: type[T] | Iterable[type[T]],
                            contact: Callable[[T], None]) -> None:
        """Adds event & func to the registry"""

        events = (event,) if isinstance(event, type) else event

        for e in events:
            self._registry[e][contact] = None


    def publish(self, *event: BaseEvent) -> None:
        '''Adds event to the queue'''
        self._queue.extend(event)


    def dispatch_next(self) -> None:
        '''Executes based on relevant event'''
        if len(self._queue) == 0:
            return

        _next: BaseEvent = self._queue.popleft()
        _handlers: dict[Callable, None] = {}

        #Solves events ignoring BaseEvent
        for cls in type(_next).mro():
            if issubclass(cls, BaseEvent) and cls in self._registry:
                for func in self._registry[cls]:
                    _handlers[func] = None

        for func in _handlers:
            try:
                func(_next)
            except Exception as error:
                self._errors.append(error)

    def drain(self, max_iteration: int = 1000) -> int:
        '''Drains queue until empty'''

        count = 0

        while count < max_iteration and len(self._queue) > 0:
            self.dispatch_next()
            count += 1

        return count


