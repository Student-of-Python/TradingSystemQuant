# External strategies

Cloned research repos linked into TradingSystemQuant via adapters in
`src/strategy/bridges/`.

| Folder | Upstream | Role |
|---|---|---|
| `MARL_strategy/` | https://github.com/nealp/MARL_strategy | Multi-agent SAC portfolio + meta allocator |
| `lstm-put-credit-spread/` | https://github.com/ikinikar/lstm-put-credit-spread | LSTM vol forecast → put credit spread (QuantConnect) |

## How they connect

Each repo stays intact under `external/`. Thin bridges implement our
`Strategy` protocol (`on_warmup` / `on_bar` → `StrategyOutput`) so they can
run through `TradingPipeline` / FakeBroker like SMA and mean reversion.

| Bridge | Source of truth | What `on_bar` does |
|---|---|---|
| `MarlMetaStrategy` | `MARL_strategy/results/*_test_weights.csv` + meta allocation | Rebalances a focus ticker (default AAPL) when blended weight crosses thresholds |
| `LstmPutCreditSpreadStrategy` | Ported LSTM (no QuantConnect) | BUY/SELL SPY proxy when vol-up forecast would open/close a put credit spread |

## Run natively (upstream scripts)

```bash
# MARL smoke test (needs its own venv + requirements)
cd external/MARL_strategy
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python test_stages.py

# LSTM: QuantConnect cloud / LEAN for full options; local bridge uses Keras
cd external/lstm-put-credit-spread
# see src/strategy/bridges/lstm_pcs.py for the standalone path
```

## Run linked into this system

```bash
# From repo root
PYTHONPATH=. python scripts/run_linked_strategies.py
PYTHONPATH=. python scripts/run_external_marl.py
PYTHONPATH=. python scripts/run_external_lstm.py
```
