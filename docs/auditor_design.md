# Design Document: System Auditor (Flight Recorder)

**Author:** Gleb    
**System:** Event-Driven Quantitative Trading Platform  
**Component:** `src/core/audit.py`  
**Status:** DRAFT (Under Review)  
**Target Python Version:** 3.13+

---

## 1. Executive Summary & Purpose

In a quantitative trading system, execution and risk decisions happen in sub-millisecond to millisecond intervals. When an unintended trade or algorithmic malfunction occurs, post-mortem debugging cannot rely on unstructured print statements or standard text logs.

The **Auditor** acts as the system's **Flight Recorder ("Black Box")**:
1. **Immutable Audit Trail:** Records every single event (`BaseEvent` and its subclasses) traversing the `EventRouter`.
2. **Deterministic Replay:** Enables full backtest and live-session replay by reconstructing the exact sequence of events step-by-step.
3. **Regulatory & Club Compliance:** Provides a tamper-evident record of strategy signals, risk approvals, order generation, and broker fills.
4. **Zero Domain Pollution:** Acts as a passive observer. No domain entity (Strategy, Risk Rule, Order) knows the Auditor exists.

---

## 2. Architectural Placement

Following our Clean Architecture 3-Zone Model:

```
+--------------------------------------------------------------+
| Zone 1: External / Infrastructure (Adapters, IO, DB, Files)   |
|   --> [ Auditor (File/Disk Writer) ]                          |
|   --> [ CsvDataFeed ]                                        |
|   --> [ BrokerClient ]                                       |
+--------------------------------------------------------------+
                           |
                           v
+--------------------------------------------------------------+
| Zone 2: Application / Spine (Orchestration & Routing)        |
|   --> [ EventRouter ] <--- (Auditor subscribes to BaseEvent)  |
|   --> [ Simulation Engine ]                                  |
|   --> [ StrategyManager, RiskManager, ExecutionManager ]     |
+--------------------------------------------------------------+
                           |
                           v
+--------------------------------------------------------------+
| Zone 3: Pure Domain (Core Math & Entities)                   |
|   --> MarketBar, Signal, Order, Fill                         |
|   --> Pure Python, zero IO, zero framework dependencies      |
+--------------------------------------------------------------+
```

The Auditor lives entirely in **Zone 1 (Infrastructure)**. It depends only on the event contracts exposed by **Zone 2**.

---

## 3. Core Functional Requirements

### 3.1 Polymorphic Event Subscription
- The Auditor registers with `EventRouter` using the base class:
  ```python
  router.subscribe(BaseEvent, auditor.record)
  ```
- Because `EventRouter` walks the Method Resolution Order (`cls in type(_next).mro()`), the Auditor receives **100% of all events** without requiring individual subscriptions for each subclass.

### 3.2 Append-Only Structured Storage (JSON Lines / JSONL)
- **Format:** Each event is serialized as a single, valid JSON object followed by a newline (`\n`).
- **Why JSONL?**
  - **O(1) Append Speed:** Never rewrites the file; append-only file operations are ultra-fast and operating-system buffered.
  - **Streaming & Replay:** Replay engines can parse line-by-line using constant $O(1)$ memory without loading gigabytes of data into RAM.
  - **Tooling Compatibility:** Directly compatible with command-line utilities (`grep`, `jq`, `ripgrep`), Python pandas/polars (`pl.read_ndjson`), and cloud logging ingestion (Datadog, Elastic).

### 3.3 Strict Serialization Standard
Every line written to the audit log must conform to the standard event schema:

```json
{
  "event_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
  "event_tag": "MARKET_BAR",
  "created_at": "2026-11-16T20:30:00.123456+00:00",
  "event_type": "MarketBarEvent",
  "payload": {
    "symbol": "AAPL",
    "open": 225.50,
    "high": 226.10,
    "low": 225.20,
    "close": 225.80,
    "volume": 14500
  }
}
```

#### Serialization Constraints:
1. `UUID` $\rightarrow$ string (`str(uuid)`).
2. `datetime` $\rightarrow$ ISO 8601 string in UTC (`dt.isoformat()`).
3. `Enum` $\rightarrow$ enum value or name (`enum.value`).
4. `Decimal` $\rightarrow$ float or string for financial precision (`str(d)` or `float(d)`).
5. Unsupported types must be safely converted or flagged, never crashing the event bus.

---

## 4. Non-Functional Requirements & Performance

1. **Non-Blocking / Minimal Overhead:**
   - Recording an event must not introduce latency spikes into the critical trading path.
   - For MVP / Backtesting: Buffered synchronous writes with periodic `.flush()`.
   - For Live Trading (Future): In-memory lock-free ring buffer drained by a background worker thread.
2. **Crash Resilience:**
   - If writing to disk fails (e.g., disk full, permission error), the Auditor must **never crash the trading loop**.
   - Failures must be redirected to `sys.stderr` or an emergency fallback stream.
3. **Lifecycle Compliance:**
   - Must implement the `Lifecycle` protocol (`start()`, `stop()`).
   - Must implement the Context Manager protocol (`__enter__`, `__exit__`) to guarantee open file handles are flushed and closed properly upon engine exit or exception.

---

## 5. Configuration & Public Interface

```python
from dataclasses import dataclass
from pathlib import Path
from collections import deque
from typing import Sequence

@dataclass(frozen=True)
class AuditorConfig:
    """Configuration for the EventAuditor flight recorder."""
    output_dir: Path = Path("logs/audit")
    flush_on_write: bool = False       # Set True for live/debug, False for backtesting
    buffer_size: int = 100             # Flush to disk every N events when buffered
    max_memory_events: int = 1000      # Size of in-memory ring buffer (0 to disable)
    retention_days: int = 7            # Delete rotated logs older than N days
    compress_rotated: bool = True      # Compress closed logs to .jsonl.gz

class EventAuditor(Lifecycle):
    """
    Subscribes to BaseEvent on the EventRouter and records all events
    to an append-only JSONL stream with rolling memory retention, 
    daily rotation, and compression.
    """
    def __init__(self, config: AuditorConfig | None = None) -> None: ...

    def record(self, event: BaseEvent) -> None:
        """Handler registered with router.subscribe(BaseEvent, auditor.record)."""
        ...

    @property
    def recent_events(self) -> Sequence[BaseEvent]:
        """Inspect recent events from the in-memory ring buffer (O(1) access)."""
        ...

    def flush(self) -> None:
        """Forces buffered memory writes to disk."""
        ...

    def rotate_and_prune(self) -> None:
        """Rotates current log, compresses rotated files, and deletes logs older than retention_days."""
        ...

    def start(self) -> None:
        """Prepares log directory, active file handle, and runs initial retention prune."""
        ...

    def stop(self) -> None:
        """Flushes remaining buffers, safely closes handles, and compresses the final log."""
        ...

    def __enter__(self) -> "EventAuditor": ...
    def __exit__(self, exc_type, exc_val, exc_tb) -> None: ...
```

---

## 6. Accepted Architectural Decisions

### Decision 1: Configurable Flush Strategy (`flush_on_write: bool`)
- **Decision:** Expose `flush_on_write: bool = False` in `AuditorConfig`.
- **Rationale:** In high-speed simulation / production trading, I/O syscalls cannot hijack the CPU on every single tick. Buffering with periodic flushes keeps the hot path lean, while enabling `flush_on_write=True` remains available for live debugging.

### Decision 2: Automatic Reflection Serialization (Option A)
- **Decision:** Use recursive reflection on dataclasses via `dataclasses.asdict(event)` paired with a robust serialization encoder.
- **Rationale:** Keeps domain entities pure. Junior Analysts writing strategies or execution models do not need to implement or maintain repetitive `.to_dict()` boilerplate on their events. The Auditor handles standard types (`UUID`, `datetime`, `Enum`, `Decimal`) automatically.

### Decision 3: In-Memory Ring Buffer & Production Log Lifecycle
- **Decision:** Maintain a fixed-size `collections.deque(maxlen=max_memory_events)` in memory, combined with daily file rotation, `.gz` compression, and a configurable `retention_days` pruning policy.
- **Rationale:** 
  1. The in-memory buffer allows unit tests and UI dashboards to inspect the last $N$ events instantaneously without reading back from disk.
  2. Rotating and gzipping audit logs prevents unbounded disk usage during multi-day live runs or extensive parameter sweeps.

