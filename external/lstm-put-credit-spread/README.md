# Volatility-Based Put Credit Spread Trading with LSTMs

A QuantConnect algorithm that trades SPY put credit spreads, gated by an LSTM model that predicts whether next-day realized volatility will rise or fall. The strategy only opens new positions when the model expects volatility to increase, since higher volatility typically means richer premiums for credit spreads.

---

## Strategy Overview

A **put credit spread** sells a higher-strike put (K1) for premium and buys a lower-strike put (K2) as a hedge, producing a defined-risk, defined-reward position that profits as long as the underlying stays above K1 at expiration.

Higher implied volatility (VIX) inflates option premiums, but also raises the odds of the underlying moving against the position. Rather than trade that tradeoff blindly, the strategy uses a time-series forecasting model to predict next-day volatility direction, and only takes on exposure when the forecast, and the model's recent accuracy, both support it.

## How It Works

1. **Forecast**: A bidirectional LSTM takes the last 10 timesteps of engineered features (SPY price, VIX, MACD, Bollinger Bands, realized volatility) and outputs a probability that next-day realized volatility will be higher than today's.
2. **Continuously retrain**: The model is periodically retrained on a trailing window and re-evaluated on a held-out test split, so it adapts as market regimes shift.
3. **Self-gate on model quality**: The model is only trusted if it clears a 50% test-accuracy bar. If it fails, the algorithm defaults to zero exposure rather than trading on a degraded signal.
4. **Enter on signal**: If the model passes its accuracy check and forecasts rising volatility, the algorithm looks for a K1/K2 put pair meeting a minimum premium-to-risk ratio and opens the spread.
5. **Manage risk independently**: A 2.5% stop-loss is checked every two hours, giving a hard backstop that doesn't depend on the forecast being right.
6. **Exit on signal reversal**: Positions close if the forecast flips to falling volatility or the model fails a later reliability check.

Both entry and exit are direct functions of the forecast: the options strategy is essentially a monetization layer on top of the volatility prediction.

## Repository Contents

| File | Description |
|---|---|
| `main.py` | The QuantConnect `QCAlgorithm` implementation: data ingestion, indicators, feature engineering, LSTM scheduling, option chain filtering, spread construction, stop-loss management. |
| `algo.py` | Defines `LSTM_Algo`, which builds and compiles the Keras LSTM model used by `main.py`. |

## Model Architecture

```
Input (sequence_length=10, features=9)
  -> Bidirectional LSTM (50 units, return_sequences=True)
  -> Dropout (0.3)
  -> LSTM (50 units)
  -> Dropout (0.3)
  -> Dense (1, sigmoid)
```

LSTMs use gated feedback loops to retain, pass along, or discard information across a sequence, which suits time-series data where the relevant signal can be several steps removed from the prediction point. Three advantages matter here:

- **Sequential analysis**: reasoning over a rolling 10-day window catches build-ups or unwinds in volatility a single day's reading would miss.
- **Reduced tunnel vision**: the bidirectional layer learns how features co-move rather than fixating on one feature.
- **Efficient use of limited data**: weight sharing across timesteps helps the model generalize despite frequent retraining on comparatively small windows.

Dropout (0.3) after each recurrent layer controls overfitting given the retraining cadence. Optimizer: Adam (lr 0.001). Loss: MSE. Batch size 16, 50 epochs.

**Features**: SPY close, VIX close, MACD (value, signal, histogram), Bollinger upper/lower bands, realized volatility (20-period rolling std, annualized). All nine are standardized and reshaped into overlapping 10-step sequences. Labels compare each day's realized volatility to the next day's. The train/validation/test split is chronological, not shuffled, so the model is always tested on data after what it trained on.

## Key Parameters (`main.py`)

| Parameter | Default | Description |
|---|---|---|
| `minimum_premium_pct` | 0.05 | Min net premium as % of max risk to open a spread |
| `K2_to_K1_ratio` | 0.95 | Max ratio of long put strike to short put strike |
| `min_expiry_days` | 50 | Min days to expiration (max is 2x this value) |
| `stop_loss_pct` | -2.5 | Unrealized P&L % that triggers full liquidation |

Options are filtered to strikes within ±15 of the underlying and expirations between `min_expiry_days` and `2 * min_expiry_days` days out.

## Risk Management

- **2.5% stop-loss**, checked every two hours, applied to aggregate unrealized P&L across all open SPY option positions.
- 5% and 10% stop-losses tested worse: larger drawdowns with no offsetting benefit to returns. 2.5% keeps losses small and incremental rather than occasional and large.
- No new positions open while one is active. A model below the 50% accuracy bar is discarded in favor of no trading.

## Backtest Results

| Period | Returns | **Sharpe Ratio** | Max Drawdown | Orders | SPY Buy & Hold (ex. warm-up) |
|---|---|---|---|---|---|
| Jan – Jun 2024 (6 mo) | 15.10% | **2.714** | 2.4% | 39 | 10.95% |
| Jul 2023 – Jun 2024 (11 mo) | 22.47% | **0.96** | 13% | 55 | 25.28% |
| Mar – Aug 2020, COVID rebound | 29.79% | **2.204** | 12% | 36 | 23.63% |

**Sharpe ratio is the key metric here**, since raw returns don't tell the full story. In the 6-month 2024 window and the COVID rebound, Sharpe ratios above 2.2 came with drawdowns far smaller than SPY's own peak-to-trough moves (2.4% and 12%, respectively). That combination reflects the forecasting model doing its job: exposure only when the outlook is favorable, quick exits when it isn't.

The 11-month window is the outlier, with a Sharpe of 0.96 and a 13% drawdown, coinciding with the choppier October–November 2023 stretch. Even with a reasonable 22.47% return, the compressed Sharpe there shows where the model's edge weakens, and why Sharpe, not total return, is the right lens for judging this strategy.

Offline classification performance of the forecasting model: **61% accuracy**, **26% loss (MSE)**.

## Authors
Ishan Kinikar, Sanya Thakur, Shri Radhakrishnan
