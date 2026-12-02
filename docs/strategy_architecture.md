# Architecture Overview: Quantitative Strategy Subsystem

**System:** Quantitative Trading Platform  
**Target:** Strategy Architecture & Integration Blueprint  
**Audience:** Lead Infrastructure Engineer & Junior Analysts  

---

## 1. Clean Architecture: The 3-Zone Model

The strategy subsystem spans all three architectural zones, enforcing strict separation between external data, event orchestration, and pure domain math.

```mermaid
flowchart TD
    subgraph Zone1 ["Zone 1: Infrastructure (IO & External)"]
        CSV["CsvDataFeed / Market Data Store"]
    end

    subgraph Zone2 ["Zone 2: Application / Orchestration (Spine)"]
        Router["EventRouter"]
        SM["StrategyManager\n(Lifecycle & Event Adapter)"]
        Engine["Engine / Coordinator"]
    end

    subgraph Zone3 ["Zone 3: Pure Domain (Math & Alpha)"]
        Prot["Strategy (Protocol)"]
        Ind["Indicators / Feature Math"]
        SMA["SmaCrossOverStrategy"]
        Sig["Signal (Value Object)"]
        Bar["MarketBar (Value Object)"]
    end

    CSV -->|Historical Bars| Engine
    Engine -->|Warmup Batch| SM
    SM -->|Sequence of MarketBar| SMA

    Router -->|MarketBarEvent| SM
    SM -->|Unpacks event.bar| Bar
    Bar --> SMA
    SMA --> Ind
    SMA -->|Returns| Sig
    Sig --> SM
    SM -->|Wraps in SignalEvent| Router
```

---

## 2. Core Architectural Questions Answered

### 2.1 "Do we need a DataProcessor protocol?"

In institutional quant trading, there are two distinct ways to handle market data transformation:

| Approach | Where Indicator Math Lives | When to Use It | Trade-off |
| :--- | :--- | :--- | :--- |
| **Model 1: Autonomous Strategy** *(Recommended for MVP)* | Inside the Strategy domain model (e.g., Strategy maintains its own `deque` of closes). | When you have 1–5 distinct strategies with unique, specialized indicator logic. | **Highest autonomy**: each strategy is 100% self-contained and testable in isolation. Redundant if two strategies calculate the exact same 20-period SMA. |
| **Model 2: Shared Data Processor (Feature Pipeline)** | A `DataProcessor` service consumes `MarketBar`, computes features/indicators, and outputs `FeatureBar`. | When you have 20+ strategies all trading the same universe and requesting common indicators (SMA, RSI, VWAP). | **Zero redundant math**, but introduces a centralized dependency and a more complex event contract (`FeatureBarEvent`). |

**Architectural Recommendation:**
Keep the `Strategy` protocol clean: it consumes `MarketBar` and manages its own internal indicators for now. 
If you later want a `DataProcessor`, you can place it in Zone 2 as an adapter that emits an enriched `MarketBar` (or a `FeatureBar`) without changing the fundamental contract of the `StrategyManager`.

---

### 2.2 "Where does the strategy logic go?"

Strategy logic lives **exclusively in Zone 3 (Pure Domain)**.

#### What a Strategy owns (Zone 3 - Pure Domain):
- Alpha logic (moving average crossover, momentum breakout, mean reversion math).
- Local indicator state (rolling window of prices, indicator weights).
- Emitting a pure **`Signal`** Value Object (`symbol, action, units, confidence, price`).
- **Zero knowledge of**: `EventRouter`, `BaseEvent`, `MarketBarEvent`, file systems, databases, or threads.

#### What `StrategyManager` owns (Zone 2 - Application Adapter):
- Managing the lifecycle and collection of active strategies.
- Symbol filtering: Routing AAPL bars only to strategies that declared interest in AAPL.
- Bulkhead isolation: Ensuring a crash in Strategy A does not starve Strategy B.
- Event translation: Unwrapping `MarketBarEvent.bar` $\rightarrow$ calling `strategy.on_bar()` $\rightarrow$ wrapping the returned `Signal` into a `SignalEvent` $\rightarrow$ publishing to `EventRouter`.

---

### 2.3 "How do we warm up a strategy?"

Strategies that use mathematical indicators (e.g., a 50-period SMA or 14-period RSI) cannot trade immediately. On tick 1 of a live session or simulation, the 50-period SMA is empty. If it tries to trade, it either crashes (`IndexError`) or trades on invalid data.

Warmup is a **Lifecycle Phase** that occurs **before the trading engine starts the live event loop**:

```mermaid
sequenceDiagram
    autonumber
    actor Operator as Engine / Orchestrator
    participant Data as DataManager
    participant SM as StrategyManager
    participant Strat as SmaCrossOverStrategy
    participant Router as EventRouter

    Note over Operator, Router: PHASE 1: INITIALIZATION
    Operator->>SM: register_subscriptions(router)
    SM->>Router: subscribe(MarketBarEvent, on_market_bar)

    Note over Operator, Router: PHASE 2: WARMUP (Synchronous Batch)
    Operator->>SM: get_required_warmup_bars()
    SM->>Strat: warmup_lookback (e.g. 50 bars)
    Operator->>Data: fetch_historical_bars(symbols, lookback=50)
    Data-->>Operator: Sequence[MarketBar]
    Operator->>SM: warmup(historical_bars)
    SM->>Strat: on_warmup(bars)
    Note over Strat: Fills deque, computes initial SMAs.<br/>NO SIGNALS PUBLISHED.

    Note over Operator, Router: PHASE 3: LIVE TICKING (Event Driven)
    Router->>SM: on_market_bar(MarketBarEvent)
    SM->>Strat: on_bar(bar)
    Strat-->>SM: Signal(BUY, ...)
    SM->>Router: publish(SignalEvent)
```

---

## 3. The Target Protocol Contracts

### 3.1 The Indicator Protocol (`src/strategy/indicators/base.py` or `src/strategy/base.py`)

Indicators live in **Zone 3 (Pure Domain Math)**. They maintain rolling mathematical state and know nothing about orders, signals, or routers.

```python
from typing import Protocol, Sequence
from decimal import Decimal
from src.data.domain.value import MarketBar

class Indicator(Protocol):
    """Protocol for composable technical/mathematical indicators."""

    @property
    def is_ready(self) -> bool:
        """True when enough data points have been received to calculate a valid value."""
        ...

    @property
    def value(self) -> Decimal | None:
        """Current computed indicator value, or None if not ready."""
        ...

    def update(self, bar: MarketBar) -> Decimal | None:
        """Updates internal state with a new market bar and returns the latest value."""
        ...

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        """Batches historical bars to pre-fill rolling windows before live trading."""
        ...
```

### 3.2 The Pure Domain Strategy Contract (`src/strategy/base.py`)

A Strategy only handles the **trading logic** (when to enter/exit), composing one or more `Indicator` objects.

```python
from typing import Protocol, Sequence
from src.data.domain.value import MarketBar
from src.strategy.domain.value import Signal

class Strategy(Protocol):
    """Protocol for pure trading strategies (Zone 3)."""

    @property
    def strategy_id(self) -> str:
        """Unique identifier (e.g., 'sma_crossover_20_50')."""
        ...

    @property
    def symbols(self) -> Sequence[str]:
        """Tickers this strategy trades (e.g., ['AAPL', 'MSFT'])."""
        ...

    @property
    def warmup_lookback(self) -> int:
        """Maximum number of historical bars needed across all composed indicators."""
        ...

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        """Feeds historical bars into internal indicators to prepare for live ticking."""
        ...

    def on_bar(self, bar: MarketBar) -> Signal | None:
        """Evaluates a new market bar and returns an alpha signal, or None."""
        ...
```

### 3.3 The Application Manager Contract (`src/strategy/manager.py`)

The manager is a **Zone 2 Adapter** that bridges between the asynchronous event infrastructure and the synchronous domain models.

```python
from typing import Sequence
from src.core.protocols import Subscribable, Lifecycle
from src.core.router import EventRouter
from src.data.domain.events import MarketBarEvent
from src.data.domain.value import MarketBar
from src.strategy.base import Strategy

class StrategyManager(Subscribable, Lifecycle):
    """
    Zone 2 Adapter: Coordinates strategies, routes bars, 
    un-envelopes MarketBarEvents, and envelopes SignalEvents.
    """
    def __init__(self, strategies: Sequence[Strategy]) -> None: ...
    def register_subscriptions(self, router: EventRouter) -> None: ...
    def warmup(self, bars_by_symbol: dict[str, Sequence[MarketBar]]) -> None: ...
    def on_market_bar(self, event: MarketBarEvent) -> None: ...
```

---

## 4. Architectural Clarifications: Warmup Phase

### Lifecycle Method vs. `WarmupEvent`

Can warmup be triggered by a `WarmupEvent` on the router, or should it be a direct method (`manager.warmup(...)`)?

| Pattern | How It Works | Trade-off |
| :--- | :--- | :--- |
| **Direct Lifecycle Method** *(Recommended)* | Engine calls `manager.warmup(bars)` synchronously during the boot sequence *before* `engine.start()`. | **Deterministic & Safe**: Guarantees zero market bars can be processed before warmup completes. No race conditions. |
| **`WarmupEvent` on Router** | Engine publishes `WarmupEvent(bars)` to the event bus. Manager handles it asynchronously. | Asynchronous, but introduces the risk that a `MarketBarEvent` could sneak into the queue before or during warmup. |

**Decision:** Use the **Direct Lifecycle Method** (`manager.warmup()`) during system initialization. The system stays strictly staged: `Initialize` $\rightarrow$ `Warmup` $\rightarrow$ `Start Live Event Loop`.

---

## 5. Key Takeaways for Working with Rudra

1. **The Strategy is a Pure Math Brain:** It lives in Zone 3 (Ivory Tower) and only understands `MarketBar` and `Signal`. It never imports `EventRouter` or `BaseEvent`.
2. **StrategyManager is the Gatekeeper:** It lives in Zone 2, catches `MarketBarEvent`, unpacks `event.bar`, checks if the strategy trades that symbol, safely invokes `on_bar`, and publishes the resulting `SignalEvent`.
3. **Warmup is Batch, Trading is Event-Driven:** `on_warmup` takes a batch sequence of historical bars synchronously before the engine starts dispatching live ticks.
