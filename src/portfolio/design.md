# Bounded Context Charter: Portfolio Management (Accounting & Drift)

> **Context Owner**: Gleb  
> **Mission**: Track virtual per-strategy cash and positions in exact `Decimal` math, aggregate global net exposure, and reconcile internal ledgers against physical broker balances.

---

## 1. The DDD Philosophy & Guardrails

1. **The Purity Rule (Domain Isolation)**  
   `src/portfolio/domain/` uses pure Python standard library + `src.core` only. Never import broker SDKs, `pandas`, HTTP clients, or sibling domain packages directly.
2. **Virtual Attribution vs. Physical Netting**  
   Multiple strategies share one physical brokerage account. Each `StrategyAccount` maintains an isolated virtual cash allowance and `Position` ledger, while `Portfolio.net_quantity(symbol)` sums across all virtual accounts to reflect physical broker exposure.
3. **Zero Silent Drift (Reconciliation & Accounting Invariants)**  
   * $\sum \text{strategy\_quantity}(s, \text{sym}) == \text{net\_quantity}(\text{sym})$
   * $\text{total\_equity} == \text{initial\_cash} + \text{total\_realized\_pnl} + \text{total\_unrealized\_pnl}$
   * Any disagreement between virtual net positions/cash and the physical broker triggers `ReconciliationDriftEvent` immediately.
4. **The Decoupling Rule (Event-Driven Boundary)**  
   `PortfolioManager` consumes execution fills and market bar marks via `EventRouter` and interacts with external broker account balances strictly through the `BrokerAccountPort` protocol.
