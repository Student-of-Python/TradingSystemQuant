'''
src/audit/json_auditor.py
'''
from collections import deque
from collections.abc import Callable, Sequence
from datetime import date, datetime, timezone
import gzip
import os
from pathlib import Path
import re
import shutil
import sys
from types import TracebackType
from typing import Self, TextIO

from src.audit.protocol import AuditorConfig
from src.audit.serialization import serialize_event
from src.core.base_event import BaseEvent
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.router import EventRouter

_LOG_PREFIX = "audit_"
_JSONL_SUFFIX = ".jsonl"
_LOG_NAME_PATTERN = re.compile(r"^audit_(\d{4}-\d{2}-\d{2})\.jsonl(?:\.gz)?$")


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _parse_log_date(filename: str) -> date | None:
    match = _LOG_NAME_PATTERN.match(filename)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _compress_to_gzip(source: Path) -> None:
    target = source.with_suffix(source.suffix + ".gz")
    tmp_target = source.with_suffix(source.suffix + ".gz.tmp")
    try:
        with source.open("rb") as src, gzip.open(tmp_target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.replace(tmp_target, target)
        source.unlink()
    except OSError:
        tmp_target.unlink(missing_ok=True)
        raise


class JsonLinesAuditor:
    '''Append-only JSONL event auditor with buffering, rotation, and retention.'''

    def __init__(
        self,
        config: AuditorConfig | None = None,
        *,
        clock: Callable[[], date] | None = None,
    ) -> None:
        if config is None:
            self._config = AuditorConfig()
        elif isinstance(config, AuditorConfig):
            self._config = config
        else:
            raise InitializationInvalidDataValue(
                f"Expected AuditorConfig or None, got {type(config)}"
            )

        self._today = clock if clock is not None else _utc_today
        self._recent_events: deque[BaseEvent] = deque(maxlen=self._config.max_memory_events)
        self._file: TextIO | None = None
        self._current_date: date | None = None
        self._unflushed_count = 0
        self._is_started = False

    @property
    def recent_events(self) -> Sequence[BaseEvent]:
        '''Snapshot of recent events retained in memory.'''
        return tuple(self._recent_events)

    @property
    def is_started(self) -> bool:
        return self._is_started

    def register_subscriptions(self, router: EventRouter) -> None:
        '''Subscribes to BaseEvent to capture all polymorphic events.'''
        router.subscribe(BaseEvent, self.record)

    def start(self) -> None:
        '''Opens active audit log file and runs initial rotation/retention cleanup.'''
        if self._is_started:
            return
        self._config.output_dir.mkdir(parents=True, exist_ok=True)
        self._open_for_date(self._today())
        self._is_started = True
        self.rotate_and_archive()

    def stop(self) -> None:
        '''Flushes buffered writes and closes the active file handle.'''
        if not self._is_started:
            return
        try:
            self.flush()
            if self._file is not None:
                self._file.close()
        except OSError as exc:
            sys.stderr.write(f"EventAuditor close failed: {exc}\n")
        finally:
            self._file = None
            self._current_date = None
            self._is_started = False

    def flush(self) -> None:
        '''Forces buffered lines to disk.'''
        if self._file is None:
            self._unflushed_count = 0
            return
        try:
            self._file.flush()
        except OSError as exc:
            sys.stderr.write(f"EventAuditor flush failed: {exc}\n")
        finally:
            self._unflushed_count = 0

    def record(self, event: BaseEvent) -> None:
        '''Records an event in memory and appends it to the active JSONL file.'''
        self._recent_events.append(event)
        if not self._is_started:
            raise RuntimeError("JsonLinesAuditor must be started before recording events.")

        try:
            today = self._today()
            if today != self._current_date:
                self._rollover(today)

            line = serialize_event(event)
            if self._file is None:
                return
            self._file.write(line + "\n")
            self._unflushed_count += 1
            if self._config.flush_on_write or self._unflushed_count >= self._config.buffer_size:
                self.flush()
        except Exception as exc:
            sys.stderr.write(f"EventAuditor record failed for {event.event_tag}: {exc}\n")

    def rotate_and_archive(self) -> None:
        '''Compresses closed log files and deletes logs past retention_days.'''
        if not self._config.output_dir.exists():
            return

        today = self._today()
        for entry in sorted(self._config.output_dir.iterdir()):
            if not entry.is_file():
                continue
            file_date = _parse_log_date(entry.name)
            if file_date is None or file_date >= today:
                continue

            age_days = (today - file_date).days
            if age_days > self._config.retention_days:
                try:
                    entry.unlink()
                except OSError as exc:
                    sys.stderr.write(f"EventAuditor prune failed for {entry}: {exc}\n")
                continue

            if self._config.compress_rotated and entry.name.endswith(_JSONL_SUFFIX):
                try:
                    _compress_to_gzip(entry)
                except OSError as exc:
                    sys.stderr.write(f"EventAuditor compress failed for {entry}: {exc}\n")

    def _open_for_date(self, target_date: date) -> None:
        path = self._config.output_dir / f"{_LOG_PREFIX}{target_date.isoformat()}{_JSONL_SUFFIX}"
        self._file = path.open("a", encoding="utf-8")
        self._current_date = target_date
        self._unflushed_count = 0

    def _rollover(self, new_date: date) -> None:
        self.flush()
        if self._file is not None:
            self._file.close()
            self._file = None
        self._open_for_date(new_date)
        self.rotate_and_archive()

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()
