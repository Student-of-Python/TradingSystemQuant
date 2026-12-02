from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
import gzip
import json
from pathlib import Path
from uuid import UUID
import pytest

from src.audit import AuditorConfig, JsonLinesAuditor, serialize_event
from src.core.base_event import BaseEvent
from src.core.results.exceptions import InitializationInvalidDataValue
from src.core.router import EventRouter


class SampleSide(Enum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True)
class NestedDetail:
    price: Decimal
    side: SampleSide


@dataclass(frozen=True)
class SampleEvent(BaseEvent):
    symbol: str
    qty: int
    active: bool
    ratio: float
    note: str | None
    detail: NestedDetail
    tags: tuple[str, ...]
    meta: dict[str, int]
    raw: bytes


def test_config_rejects_invalid_and_boolean_values(tmp_path: Path) -> None:
    valid = AuditorConfig(output_dir=tmp_path, buffer_size=10, max_memory_events=0, retention_days=0)
    assert valid.buffer_size == 10

    for bad_buf in (0, -1, True, False, "10"):
        with pytest.raises(InitializationInvalidDataValue):
            AuditorConfig(output_dir=tmp_path, buffer_size=bad_buf)  # type: ignore[arg-type]

    for bad_mem in (-1, True, False, "5"):
        with pytest.raises(InitializationInvalidDataValue):
            AuditorConfig(output_dir=tmp_path, max_memory_events=bad_mem)  # type: ignore[arg-type]

    for bad_ret in (-1, True, False, "7"):
        with pytest.raises(InitializationInvalidDataValue):
            AuditorConfig(output_dir=tmp_path, retention_days=bad_ret)  # type: ignore[arg-type]

    with pytest.raises(InitializationInvalidDataValue):
        AuditorConfig(output_dir=str(tmp_path))  # type: ignore[arg-type]

    with pytest.raises(InitializationInvalidDataValue):
        AuditorConfig(output_dir=tmp_path, flush_on_write="yes")  # type: ignore[arg-type]

    with pytest.raises(InitializationInvalidDataValue):
        AuditorConfig(output_dir=tmp_path, compress_rotated=1)  # type: ignore[arg-type]


def test_serialize_event_handles_types_and_non_finite_floats() -> None:
    est = timezone(timedelta(hours=-5))
    created = datetime(2026, 11, 30, 8, 30, 0, tzinfo=est)
    event = SampleEvent(
        created_at=created,
        symbol="AAPL",
        qty=5,
        active=True,
        ratio=float("nan"),
        note=None,
        detail=NestedDetail(price=Decimal("225.50"), side=SampleSide.BUY),
        tags=("alpha", "test"),
        meta={"window": 20},
        raw=b"ok",
    )

    data = json.loads(serialize_event(event))
    assert UUID(data["event_id"]) == event.event_id
    assert data["event_tag"] == event.event_tag
    assert data["created_at"] == "2026-11-30T13:30:00+00:00"
    assert data["event_type"] == "SampleEvent"

    payload = data["payload"]
    assert payload["symbol"] == "AAPL"
    assert payload["qty"] == 5
    assert payload["active"] is True
    assert payload["ratio"] == "nan"
    assert payload["note"] is None
    assert payload["detail"] == {"price": "225.50", "side": "BUY"}
    assert payload["tags"] == ["alpha", "test"]
    assert payload["meta"] == {"window": 20}
    assert payload["raw"] == "ok"


def test_serialize_event_rejects_naive_datetime() -> None:
    naive = datetime(2026, 11, 30, 8, 30, 0)
    event = BaseEvent(created_at=naive)
    with pytest.raises(ValueError, match="Unknown datetime timezone"):
        serialize_event(event)


def test_auditor_requires_start_and_supports_context_manager(tmp_path: Path) -> None:
    auditor = JsonLinesAuditor(AuditorConfig(output_dir=tmp_path))
    with pytest.raises(RuntimeError):
        auditor.record(BaseEvent())

    with auditor as active:
        assert active.is_started is True
        active.start()
        active.record(BaseEvent())

    assert auditor.is_started is False
    auditor.stop()
    log_files = list(tmp_path.glob("audit_*.jsonl"))
    assert len(log_files) == 1
    assert len(log_files[0].read_text(encoding="utf-8").splitlines()) == 1


def test_auditor_captures_subclasses_via_router_and_limits_memory(tmp_path: Path) -> None:
    @dataclass(frozen=True)
    class OrderPlaced(BaseEvent):
        ticker: str

    router = EventRouter()
    config = AuditorConfig(output_dir=tmp_path, flush_on_write=True, max_memory_events=2)
    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)) as auditor:
        auditor.register_subscriptions(router)
        events = [OrderPlaced(ticker="AAPL"), OrderPlaced(ticker="MSFT"), OrderPlaced(ticker="NVDA")]
        router.publish(*events)
        assert router.drain() == 3

        assert len(auditor.recent_events) == 2
        assert [e.ticker for e in auditor.recent_events] == ["MSFT", "NVDA"]  # type: ignore[attr-defined]

    lines = (tmp_path / "audit_2026-11-30.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert [json.loads(line)["payload"]["ticker"] for line in lines] == ["AAPL", "MSFT", "NVDA"]


def test_auditor_disables_memory_buffer_when_zero(tmp_path: Path) -> None:
    config = AuditorConfig(output_dir=tmp_path, max_memory_events=0, flush_on_write=True)
    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)) as auditor:
        auditor.record(BaseEvent())
        assert auditor.recent_events == ()


def test_auditor_buffers_writes_until_threshold_or_stop(tmp_path: Path) -> None:
    config = AuditorConfig(output_dir=tmp_path, flush_on_write=False, buffer_size=2)
    log_path = tmp_path / "audit_2026-11-30.jsonl"

    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)) as auditor:
        auditor.record(BaseEvent())
        assert log_path.read_text(encoding="utf-8") == ""

        auditor.record(BaseEvent())
        assert len(log_path.read_text(encoding="utf-8").splitlines()) == 2

        auditor.record(BaseEvent())
        assert len(log_path.read_text(encoding="utf-8").splitlines()) == 2

    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 3


def test_auditor_rollover_compresses_closed_log_and_keeps_active_log(tmp_path: Path) -> None:
    current = [date(2026, 11, 29)]
    config = AuditorConfig(output_dir=tmp_path, flush_on_write=True, compress_rotated=True)

    with JsonLinesAuditor(config, clock=lambda: current[0]) as auditor:
        e1 = BaseEvent(created_at=datetime(2026, 11, 29, 23, 59, tzinfo=timezone.utc))
        auditor.record(e1)

        current[0] = date(2026, 11, 30)
        e2 = BaseEvent(created_at=datetime(2026, 11, 30, 0, 1, tzinfo=timezone.utc))
        auditor.record(e2)

    day1_raw = tmp_path / "audit_2026-11-29.jsonl"
    day1_gz = tmp_path / "audit_2026-11-29.jsonl.gz"
    day2_raw = tmp_path / "audit_2026-11-30.jsonl"

    assert not day1_raw.exists()
    assert day1_gz.exists()
    assert day2_raw.exists()

    with gzip.open(day1_gz, "rt", encoding="utf-8") as gz:
        day1_lines = gz.read().splitlines()
    assert len(day1_lines) == 1
    assert json.loads(day1_lines[0])["event_id"] == str(e1.event_id)

    day2_lines = day2_raw.read_text(encoding="utf-8").splitlines()
    assert len(day2_lines) == 1
    assert json.loads(day2_lines[0])["event_id"] == str(e2.event_id)


def test_auditor_retention_prunes_expired_and_preserves_recent_and_unrelated(tmp_path: Path) -> None:
    expired_gz = tmp_path / "audit_2026-11-26.jsonl.gz"
    boundary_raw = tmp_path / "audit_2026-11-27.jsonl"
    recent_gz = tmp_path / "audit_2026-11-29.jsonl.gz"
    unrelated = tmp_path / "notes.txt"

    expired_gz.write_bytes(b"old")
    boundary_raw.write_text('{"x": 1}\n', encoding="utf-8")
    recent_gz.write_bytes(b"recent")
    unrelated.write_text("keep", encoding="utf-8")

    config = AuditorConfig(output_dir=tmp_path, retention_days=3, compress_rotated=True)
    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)):
        pass

    assert not expired_gz.exists()
    assert not boundary_raw.exists()
    assert (tmp_path / "audit_2026-11-27.jsonl.gz").exists()
    assert recent_gz.exists()
    assert unrelated.exists()


def test_auditor_retention_zero_prunes_all_prior_days(tmp_path: Path) -> None:
    yesterday = tmp_path / "audit_2026-11-29.jsonl"
    yesterday.write_text('{"x": 1}\n', encoding="utf-8")

    config = AuditorConfig(output_dir=tmp_path, retention_days=0)
    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)) as auditor:
        auditor.record(BaseEvent())

    assert not yesterday.exists()
    assert (tmp_path / "audit_2026-11-30.jsonl").exists()


def test_auditor_isolates_serialization_and_write_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    naive_event = BaseEvent(created_at=datetime(2026, 11, 30, 12, 0))
    config = AuditorConfig(output_dir=tmp_path, flush_on_write=True)

    with JsonLinesAuditor(config, clock=lambda: date(2026, 11, 30)) as auditor:
        auditor.record(naive_event)
        auditor.record(BaseEvent())

    err = capsys.readouterr().err
    assert "EventAuditor record failed" in err
    assert len(auditor.recent_events) == 2
    lines = (tmp_path / "audit_2026-11-30.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
