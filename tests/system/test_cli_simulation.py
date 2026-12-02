'''
tests/system/test_cli_simulation.py

System-level end-to-end CLI smoke test driving a full CSV simulation to disk.
'''
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from src.cli import main

_UTC = timezone.utc


def test_cli_runs_end_to_end_csv_simulation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = tmp_path / "aapl.csv"
    audit_dir = tmp_path / "audit"
    header = "symbol,timestamp,resolution,open,high,low,close,volume,vwap,trade_count\n"
    closes = ["100", "100", "100", "100", "100", "110", "115", "85"]
    rows = [header]
    for day, close in enumerate(closes, start=1):
        ts = datetime(2026, 11, day, 14, 30, tzinfo=_UTC).isoformat()
        rows.append(f"AAPL,{ts},DAILY,{close},{close},{close},{close},1000,,\n")
    csv_path.write_text("".join(rows), encoding="utf-8")

    exit_code = main(
        [
            "--csv",
            str(csv_path),
            "--symbol",
            "AAPL",
            "--start",
            "2026-11-01T00:00:00Z",
            "--end",
            "2026-11-10T00:00:00Z",
            "--audit-dir",
            str(audit_dir),
            "--cash",
            "50000",
        ]
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "bars=8" in out
    assert "reconciliation=ReconciliationPassedEvent" in out

    audit_files = list(audit_dir.glob("audit_*.jsonl"))
    assert len(audit_files) == 1
    events = [json.loads(line)["event_type"] for line in audit_files[0].read_text(encoding="utf-8").splitlines()]
    assert "SignalEvent" in events
    assert "FillEvent" in events
    assert events[-1] == "ReconciliationPassedEvent"
