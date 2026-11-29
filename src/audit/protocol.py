'''
src/audit/protocol.py
'''
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.base_event import BaseEvent
from src.core.protocols import Lifecycle, Subscribable
from dataclasses import dataclass
from pathlib import Path
from collections import deque
from typing import Sequence, Protocol

from src.core.router import EventRouter


@dataclass(frozen = True)
class AuditorConfig:
    output_dir: Path = Path("logs/audit")
    flush_on_write: bool = False       # Set True for live/debug, False for backtesting
    buffer_size: int = 100             # Flush to disk every N events when buffered
    max_memory_events: int = 1000      # Size of in-memory ring buffer (0 to disable)
    retention_days: int = 7            # Delete rotated logs older than N days
    compress_rotated: bool = True      # Compress closed logs to .jsonl.gz

    def __post_init__(self):
        if not isinstance(self.buffer_size, int) and self.buffer_size < 1:
            raise InitializationInvalidDataValue(f"Buffer must be >= 1, got {self.buffer_size}, a {type(self.buffer_size)}")
        if not isinstance(self.max_memory_events, int) and self.max_memory_events < 0:
            raise InitializationInvalidDataValue(f"Memory must be >= 0, got {self.max_memory_events}, a {type(self.max_memory_events)}")
        if not isinstance(self.retention_days, int) and self.retention_days < 0:
            raise InitializationInvalidDataValue(f"Retention must be >= 0, got {self.retention_days}, a {type(self.retention_days)}")
        if not isinstance(self.output_dir, Path):
            raise InitializationInvalidDataValue(f"Path should be type Path, not {type(Path)}")


class EventAuditor(Lifecycle, Subscribable, Protocol):
    def __init__(self, config: AuditorConfig) -> None:
        ...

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

    def rotate_and_archive(self) -> None:
        ...


    @property
    def recent_events(self) -> Sequence[BaseEvent]:
        ...

    def __enter__(self):
        ...

    def __exit__(self, exc_type, exc_val, exc_tb):
        ...
