'''
src/audit/protocol.py
'''
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.base_event import BaseEvent
from src.core.protocols import Lifecycle, Subscribable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self, Sequence
from src.core.router import EventRouter


@dataclass(frozen=True)
class AuditorConfig:
    output_dir: Path = Path("logs/audit")
    flush_on_write: bool = False
    buffer_size: int = 100
    max_memory_events: int = 1000
    retention_days: int = 7
    compress_rotated: bool = True

    def __post_init__(self):
        if not isinstance(self.buffer_size, int) or isinstance(self.buffer_size, bool) or self.buffer_size < 1:
            raise InitializationInvalidDataValue(f"Buffer must be >= 1, got {self.buffer_size}, a {type(self.buffer_size)}")
        if not isinstance(self.max_memory_events, int) or isinstance(self.max_memory_events, bool) or self.max_memory_events < 0:
            raise InitializationInvalidDataValue(f"Memory must be >= 0, got {self.max_memory_events}, a {type(self.max_memory_events)}")
        if not isinstance(self.retention_days, int) or isinstance(self.retention_days, bool) or self.retention_days < 0:
            raise InitializationInvalidDataValue(f"Retention must be >= 0, got {self.retention_days}, a {type(self.retention_days)}")

        if not isinstance(self.compress_rotated, bool):
            raise InitializationInvalidDataValue(f"Rotation should be a bool, not {type(self.compress_rotated)}")

        if not isinstance(self.flush_on_write, bool):
            raise InitializationInvalidDataValue(f"Flush should be a bool, not {type(self.flush_on_write)}")

        if not isinstance(self.output_dir, Path):
            raise InitializationInvalidDataValue(f"Path should be type Path, not {type(self.output_dir)}")


class EventAuditor(Lifecycle, Subscribable, Protocol):
    '''
    This protocol is used to record event logs
    '''

    def record(self, event: BaseEvent) -> None:
        '''Records event and its attributes'''
        ...

    def flush(self) -> None:
        '''Writes events to disk'''
        ...

    def start(self) -> None:
        ...

    def stop(self) -> None:
        ...

    def register_subscriptions(self, router: EventRouter) -> None:
        ...

    @property
    def recent_events(self) -> Sequence[BaseEvent]:
        ...

    def __enter__(self) -> Self:
        ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        ...
