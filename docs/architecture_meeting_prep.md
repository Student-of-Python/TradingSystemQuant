# Market Data Bounded Context: Architecture & Meeting Prep

> **Context Owner**: John  
> **Facilitator**: Lead Execution & Infrastructure Engineer  
> **Topic**: Subsystem Design, Clean Architecture Ports, Event Catalog & Strategy Handoff  

---

## 1. Executive Summary & Core Mission

The **Market Data** context acts as the **Inbound Anti-Corruption Layer (Border Control)** of the platform. Its singular mission is:
> *Observe the external financial world, sanitize raw vendor data into mathematically rigorous domain entities, and broadcast canonical events to downstream consumers.*

### The Boundary Golden Rule
* **Outside World (Dirty)**: Naive timestamps, floating-point numbers, vendor JSON formatting, network drops, out-of-order packets.
* **Inside World (Pure)**: Strictly UTC-aware `datetime`, exact `Decimal` math, immutable `frozen=True` domain value objects, validated invariants.

---

## 2. Overall Component Design (Hexagonal / Ports & Adapters)

```
[ External Vendor: Alpaca WebSocket / REST ]
                    │
                    ▼ (Raw JSON / WebSocket Dictionaries)
       [ 1. Adapter: AlpacaDataFeed ]
         • Implements: MarketDataProvider (Port)
         • Translates raw JSON -> MarketBar (Value Object)
         • Translates HTTP/WS network errors -> Domain Results
                    │
                    ▼ (Clean Sequence[MarketBar] or Stream)
         [ 2. Application Service: DataManager ]
                    │
                    ├── Startup Warmup Query: Feeds StrategyManager directly
                    │
                    └── Live Streaming: Wraps MarketBar in MarketBarEvent
                                │
                                ▼
         [ 3. Core: EventRouter ]
                                │
                                ├──► Subscribed Strategies (on_bar)
                                └──► Pre-Trade Risk Engine
```

### Component Roles & Responsibilities

1. **`MarketDataProvider` (Protocol / Port)**
   * Abstract interface defining what any market feed must provide.
   * Keeps the domain 100% pure (zero dependency on `alpaca-py`, `requests`, or `pandas`).
   * **Core Methods**:
     * `get_historical_bars(symbol: str, start: datetime, end: datetime, resolution: TimeResolution) -> Sequence[MarketBar]`
     * `get_historical_batch(symbol: str, start: datetime, end: datetime) -> ColumnarBarBatch` *(Optional: For 100k+ ML points)*
     * `start_stream(symbols: Sequence[str], callback: Callable[[MarketBar], None]) -> None`
     * `stop_stream() -> None`

2. **Adapters (`src/data/adapters/`)**
   * **`AlpacaDataFeed`**: Production/Paper adapter. Handles API keys, rate limits (HTTP 429), WebSocket reconnection, and converts Alpaca JSON into `MarketBar`.
   * **`CsvDataFeed` / `FakeDataFeed`**: **Mandatory for testing!** Reads offline CSV files or generates deterministic synthetic bars so the team can run test suites and strategy simulations offline without internet or API keys.

3. **`DataManager` (Application Orchestrator)**
   * Manages the lifecycle of the active data provider.
   * Exposes methods for system startup (e.g. providing historical data to `StrategyManager`).
   * When live streaming is active, receives `MarketBar` from the adapter callback, wraps it into a canonical `MarketBarEvent`, and publishes it to `EventRouter`.

---

## 3. Where Does the "Lookback Function" Belong?

**Question**: *Where should a lookback buffer (e.g., getting the last 20 bars, calculating a 14-day rolling window) live? In Market Data or Strategy?*

### The Verdict: It Belongs in the Strategy / Indicator Layer, NEVER Market Data.

#### Why Market Data Must NOT Calculate Lookbacks:
1. **Violation of Bounded Context (DDD)**: Market Data's job is **Observation**, not stateful feature calculation. Market Data does not know (and should not care) that Strategy A needs a 20-bar lookback while Strategy B needs a 50-bar lookback.
2. **Coupling & Memory Leaks**: If `DataManager` maintains lookback buffers for every symbol, it must know every strategy's indicator requirements. If 10 strategies subscribe to `AAPL`, Market Data would have to juggle multiple lookback windows, leaking memory and coupling subsystems.
3. **Encapsulation**: As established in our Strategy architecture, each **Indicator** maintains its own private circular buffer (`deque(maxlen=window)`). Market Data simply delivers the new bar; the indicator updates its own lookback internally.

---

## 4. The Market Data Event Catalog

What events should John implement in `src/data/domain/events.py`?

### 1. `MarketBarEvent` (The Primary Workhorse)
* **Inherits from**: `BaseEvent` (`frozen=True`)
* **Payload**:
  * `bar: MarketBar` (Immutable Value Object containing `symbol`, `timestamp`, `open`, `high`, `low`, `close`, `volume`)
* **Consumers**: `StrategyManager` (dispatches to strategies), `RiskEngine` (mark-to-market valuations).

### 2. `DataFeedStatusEvent` (The Chaos & Resilience Lifeline)
* **Inherits from**: `BaseEvent` (`frozen=True`)
* **Payload**:
  * `feed_name: str` (e.g., `"AlpacaWebSocket"`)
  * `status: FeedStatus` (`CONNECTED`, `DISCONNECTED`, `RECONNECTING`, `DEGRADED`)
  * `message: str`
* **Why This Is Critical**: If Alpaca's WebSocket drops in live trading, the platform cannot stay blind. The `RiskEngine` and `OrderManager` must subscribe to `DataFeedStatusEvent` to trigger emergency fail-safes (e.g., cancel open working orders or halt new entries) when the feed disconnects!

### 3. Should We Have a `WarmUpEvent` on the Event Bus?
> [!WARNING]
> **NO. A `WarmUpEvent` on the global Event Router is an Anti-Pattern.**
> 
> If you publish 500 historical warmup bars per symbol to the live `EventRouter`:
> * The `RiskEngine` will receive 500 stale bars and think live market chaos is happening.
> * The `OrderManager` might trigger false stale-order cancellations.
> * The queue gets clogged before the system even starts trading.
> 
> **The Solution**: Warmup is a **synchronous startup phase**, not an asynchronous broadcast:
> 1. System starts up.
> 2. `StrategyManager` calls `data_manager.get_historical_bars(symbol, count=200)`.
> 3. `StrategyManager` cascades those bars directly to `strategy.on_warmup(bars)`.
> 4. Once all strategies report ready, `DataManager.start_stream()` begins broadcasting live `MarketBarEvent`s to the `EventRouter`.

---

## 5. Data Contracts: Small vs. Massive Historical Datasets

Align with John on how data is passed across boundaries:

1. **Standard Live & Operational Warmup (< 1,000 bars)**:
   * **Contract**: `Sequence[MarketBar]` (backed by an immutable `tuple[MarketBar, ...]`).
   * **Types**: Pure `Decimal` prices, UTC `datetime`.
   * **Performance**: Sub-millisecond iteration, < 100KB RAM.
2. **Massive Datasets for ML (100,000+ points)**:
   * **Contract**: `ColumnarBarBatch` (Struct-of-Arrays).
   * **Implementation**: Standard library `array.array` (`'d'` for prices, `'q'` for Unix epoch ms and volume).
   * **Performance**: ~4MB RAM, zero-copy buffer sharing directly with NumPy/PyTorch.
   * **Domain Purity**: 100% standard library; zero Pandas in the domain contract.

---

## 6. Granular 1-Hour Meeting Agenda & Speaking Prompts

Use this section as your live checklist during the call. Each block includes the **goal**, the **context**, and the **exact conversational prompt** to guide John.

---

### Segment 1 (00:00 – 00:15): DDD Guardrails & Cleaning Up `src/data/feed.py`

* **Goal**: Get John to remove `pandas` from domain protocols and move dictionary parsing out of `MarketBar`.
* **Key Context**: Lines 8–10 of `src/data/feed.py` import `DataFrame` and propose `HistoricalData = pd.DataFrame | Sequence[MarketBar]`. Also, `src/data/domain/value.py` has `from_dict`.
* **Talking Points & Prompts**:
  * [ ] **The "Float Poison" Hazard**:
    > *"John, I noticed `from pandas import DataFrame` in `feed.py`. Pandas uses 64-bit IEEE floats under the hood. In trading, floats cause micro-drift (e.g. $100.10 becomes $100.09999999999999). Downstream in Risk and OMS, we require exact `Decimal`. Can we keep our core protocol returning `Sequence[MarketBar]`?"*
  * [ ] **The "Conversion Cost" Myth**:
    > *"In your comment, you were worried converting bars to `MarketBar` objects would be too slow. For warmup, strategies only need 50 to 500 bars. In Python, iterating 500 tuples takes 0.05 milliseconds—it's practically instantaneous."*
  * [ ] **What About 100k Points for ML?**:
    > *"If Rudra's ML models ever need 100k historical points, we don't need Pandas in the domain. We can use a `ColumnarBarBatch` built on Python's built-in `array.array`. It takes only 4MB of RAM, keeps our domain pure standard library, and Rudra can convert it to NumPy with zero memory copy."*
  * [ ] **Kill `from_dict` Inside the Domain Entity**:
    > *"In `domain/value.py`, there is a `from_dict` method. In Clean Architecture, the domain entity should never know what a vendor JSON dictionary looks like. What if Interactive Brokers uses different keys than Alpaca? Let's move that parsing logic into the `AlpacaDataFeed` adapter."*

---

### Segment 2 (00:15 – 00:30): `MarketBar` Invariants & Red Team Validation

* **Goal**: Define the exact mathematical invariants `MarketBar.__post_init__` must enforce to protect the platform.
* **Key Context**: If dirty data bypasses John's boundary, it poisons Rudra's indicators and triggers phantom trades.
* **Talking Points & Prompts**:
  * [ ] **The Crossed-Quote Trap**:
    > *"John, what happens if Alpaca's WebSocket has a glitch and sends us a bar where Low is $155 and High is $150? Who catches that? If it reaches Rudra's indicators, math crashes. Your `MarketBar` needs to be an impenetrable vault."*
  * [ ] **The 4 Non-Negotiable Rules in `MarketBar.__post_init__`**:
    1. **Geometric Consistency**: $\text{high} \ge \max(\text{open}, \text{close})$ and $\text{low} \le \min(\text{open}, \text{close})$ and $\text{high} \ge \text{low}$.
    2. **Strictly Positive Equity Prices**: $\text{low} > 0$ (prices cannot be zero or negative).
    3. **Volume Invariant**: $\text{volume} \ge 0$.
    4. **Timezone Invariant**: `timestamp.tzinfo is not None and timestamp.tzinfo == timezone.utc`. Naive datetimes must raise `ValueError`.
  * [ ] **Error Handling Pattern (`src/core/results/`)**:
    > *"Take a look at `src/core/results/`. In your adapter, when Alpaca returns a malformed bar or a network error, let's wrap it in a `Result.failure(error)` rather than raising an unhandled exception that crashes the live WebSocket loop."*

---

### Segment 3 (00:30 – 00:45): Ports, Adapters, and the Mandatory Test Doubles

* **Goal**: Establish the `MarketDataProvider` protocol and get John committed to building a `FakeDataFeed` first.
* **Key Context**: Development cannot stall because of Alpaca API keys, market open hours, or rate limits.
* **Talking Points & Prompts**:
  * [ ] **The Lookback Question (Setting Clean Boundaries)**:
    > *"John, you might wonder if Market Data should provide a 'lookback function' (like getting the rolling average of the last 20 bars). The answer is strictly NO. That belongs 100% inside Strategy indicators. Market Data only observes and emits raw bars. That keeps your module simple and decoupled."*
  * [ ] **The Core Port Interface**:
    > *"Let's simplify `MarketDataProvider` in `feed.py` to three methods: `get_historical_bars()`, `start_stream(symbols, callback)`, and `stop_stream()`. Keep it library-free."*
  * [ ] **The "Must-Have" Ask: `FakeDataFeed` / `CsvDataFeed`**:
    > *"Before you build the real Alpaca WebSocket adapter, can you build a `FakeDataFeed` or `CsvDataFeed`? Rudra and I need to write 100 fast unit tests for strategies without an internet connection or hitting Alpaca's HTTP 429 rate limits. If we have a Fake that returns canned bars, our test suite runs in 0.2 seconds."*

---

### Segment 4 (00:45 – 01:00): Application Orchestration, Events & Lifecycles

* **Goal**: Finalize how `DataManager` publishes to `EventRouter` and clarify how startup warmup works.
* **Key Context**: `src/core/router.py` is our in-memory event bus.
* **Talking Points & Prompts**:
  * [ ] **The Two Events to Implement**:
    1. `MarketBarEvent(BaseEvent)`: Wraps `MarketBar`. Fired every time a new bar completes.
    2. `DataFeedStatusEvent(BaseEvent)`: Tracks connection state (`CONNECTED`, `DISCONNECTED`, `RECONNECTING`).
  * [ ] **Why `DataFeedStatusEvent` is a Life-or-Death Feature**:
    > *"If your WebSocket disconnects for 10 seconds during market hours, the platform is blind. The Risk Engine and OMS need to listen to `DataFeedStatusEvent` so they can immediately pause new order submissions or cancel working limit orders if the feed goes dark."*
  * [ ] **Killing the `WarmUpEvent` Anti-Pattern**:
    > *"Let's agree NOT to publish historical warmup bars to the live `EventRouter`. If we push 500 historical bars to the router, Risk and OMS will think 500 live events just hit the engine. Warmup is a direct startup call from `StrategyManager` to `DataManager.get_historical_bars()`. Once strategies are ready, you turn on the live stream."*
  * [ ] **Wrap-Up & Deliverables**:
    * Agree on John's Phase 1 deliverable: `MarketBar` with strict `__post_init__` + complete unit tests in `tests/unit/data/`.
    * Phase 2 deliverable: `MarketDataProvider` protocol + `FakeDataFeed`.
    * Phase 3 deliverable: `DataManager` routing to `EventRouter` + `AlpacaDataFeed`.

