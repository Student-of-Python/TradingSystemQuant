'''
Bridge for https://github.com/ikinikar/lstm-put-credit-spread

The upstream algo is a QuantConnect QCAlgorithm (options + IB). This bridge:
  1. Ports the Keras LSTM builder without AlgorithmImports
  2. Builds features from equity OHLCV bars (volume from Alpaca; VIX proxied
     by realized vol when a separate VIX series is unavailable)
  3. Emits StrategyOutput BUY/SELL as a put-credit-spread *proxy* on the
     underlying: enter when the model forecasts rising vol (premium-rich),
     exit when it forecasts falling vol or fails the accuracy gate.
'''
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

from src.data.domain.value import MarketBar
from src.strategy.domain.enums import StrategyAction
from src.strategy.domain.value import StrategyOutput
from src.strategy.sizing import units_for_budget

FEATURE_COLS = [
    "S&P 500",
    "VIX",
    "MACD",
    "MACD Signal",
    "MACD Histogram",
    "Upper Band",
    "Lower Band",
    "Realized Volatility",
    "Volume",
    "Volume Ratio",
]


class StandaloneLSTMAlgo:
    '''Keras LSTM from algo.py, without QuantConnect base class.'''

    def __init__(self) -> None:
        self.lr = 0.001
        self.dropout_size = 0.3
        self.batch_size = 16
        self.epochs = 8  # lighter default for local linking demos
        self.loss = "mean_squared_error"
        self.metrics = ["accuracy"]
        self.units_per_lstm_layer = 50
        self.dense_activation = "sigmoid"

    def build(self, input_shape: tuple[int, int]) -> Any:
        from tensorflow.keras.layers import LSTM, Bidirectional, Dense, Dropout
        from tensorflow.keras.models import Sequential
        from tensorflow.keras.optimizers import Adam

        model = Sequential()
        model.add(
            Bidirectional(
                LSTM(
                    self.units_per_lstm_layer,
                    return_sequences=True,
                    input_shape=(input_shape[0], input_shape[1]),
                )
            )
        )
        model.add(Dropout(self.dropout_size))
        model.add(LSTM(self.units_per_lstm_layer, return_sequences=False))
        model.add(Dropout(self.dropout_size))
        model.add(Dense(1, activation=self.dense_activation))
        model.compile(optimizer=Adam(learning_rate=self.lr), loss=self.loss, metrics=self.metrics)
        return model


def _macd(closes: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    ema_fast = closes.ewm(span=fast, adjust=False).mean()
    ema_slow = closes.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    macd_signal = macd.ewm(span=signal, adjust=False).mean()
    hist = ema_fast - ema_slow
    return pd.DataFrame({"MACD": macd, "MACD Signal": macd_signal, "MACD Histogram": hist})


def _bollinger(closes: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    mid = closes.rolling(window).mean()
    std = closes.rolling(window).std()
    return pd.DataFrame({
        "Upper Band": mid + num_std * std,
        "Lower Band": mid - num_std * std,
    })


class LstmPutCreditSpreadStrategy:
    '''
    Strategy protocol adapter for the LSTM put-credit-spread research algo.

    Uses Alpaca OHLCV (close + volume). Without option chains here,
    BUY = would open the spread, SELL = would liquidate.
    '''

    def __init__(
        self,
        symbol: str = "SPY",
        *,
        units: Decimal = Decimal("50"),
        buffer_size: int = 500,
        sequence_length: int = 10,
        min_accuracy: float = 0.5,
        retrain_every: int = 40,
        use_keras: bool = True,
        budget: Decimal | None = None,
    ) -> None:
        self._symbol = symbol
        self._units = units
        self._budget = budget
        self._buffer_size = buffer_size
        self._sequence_length = sequence_length
        self._min_accuracy = min_accuracy
        self._retrain_every = retrain_every
        self._use_keras = use_keras
        self._closes: deque[float] = deque(maxlen=buffer_size + 50)
        self._volumes: deque[float] = deque(maxlen=buffer_size + 50)
        self._bars_since_train = 0
        self._model: Any | None = None
        self._in_position = False
        self._algo = StandaloneLSTMAlgo()
        self._keras_available: bool | None = None

    @property
    def strategy_id(self) -> str:
        return f"lstm_pcs_{self._symbol.lower()}"

    @property
    def symbol(self) -> str:
        return self._symbol

    def on_warmup(self, historical_bars: Sequence[MarketBar]) -> None:
        for bar in historical_bars:
            if bar.symbol == self._symbol:
                self._append_bar(bar)
        if len(self._closes) >= min(self._buffer_size, 80):
            self._maybe_train(force=True)

    def on_bar(self, bar: MarketBar) -> StrategyOutput | None:
        if bar.symbol != self._symbol:
            return None
        self._append_bar(bar)
        self._bars_since_train += 1
        if self._bars_since_train >= self._retrain_every:
            self._maybe_train(force=True)

        signal_up = self._forecast_vol_up()
        action = None
        if signal_up is True and not self._in_position:
            action = StrategyAction.BUY
            self._in_position = True
        elif signal_up is False and self._in_position:
            action = StrategyAction.SELL
            self._in_position = False
        elif signal_up is None and self._in_position:
            action = StrategyAction.SELL
            self._in_position = False

        if action is None:
            return None
        return StrategyOutput(
            symbol=self._symbol,
            action=action,
            units=units_for_budget(self._budget, self._units, bar.close),
            confidence=Decimal("1") if signal_up is not None else Decimal("0.5"),
            strategy_name=self.strategy_id,
            price=bar.close,
        )

    def _append_bar(self, bar: MarketBar) -> None:
        self._closes.append(float(bar.close))
        self._volumes.append(float(bar.volume))

    def _feature_frame(self) -> pd.DataFrame | None:
        need = max(80, min(self._buffer_size, 80))
        if len(self._closes) < need:
            return None
        closes = pd.Series(list(self._closes), dtype=float)
        volumes = pd.Series(list(self._volumes), dtype=float)
        macd = _macd(closes)
        bb = _bollinger(closes)
        daily = closes.pct_change().fillna(0.0)
        realized = daily.rolling(20).std() * np.sqrt(252) * 100
        vol_ma = volumes.rolling(20).mean().replace(0, np.nan)
        vol_ratio = (volumes / vol_ma).fillna(1.0)
        frame = pd.DataFrame({
            "S&P 500": closes,
            "VIX": realized.bfill().fillna(0.0),
            "MACD": macd["MACD"],
            "MACD Signal": macd["MACD Signal"],
            "MACD Histogram": macd["MACD Histogram"],
            "Upper Band": bb["Upper Band"],
            "Lower Band": bb["Lower Band"],
            "Realized Volatility": realized,
            "Volume": volumes,
            "Volume Ratio": vol_ratio,
        }).dropna()
        if len(frame) < 40:
            return None
        return frame

    def _maybe_train(self, *, force: bool = False) -> None:
        if not force and self._bars_since_train < self._retrain_every:
            return
        self._bars_since_train = 0
        frame = self._feature_frame()
        if frame is None:
            return

        if self._use_keras and self._keras_ok():
            try:
                self._train_keras(frame)
                return
            except Exception:
                self._model = None

        self._model = ("rule", frame["Realized Volatility"].iloc[-1])

    def _keras_ok(self) -> bool:
        if self._keras_available is not None:
            return self._keras_available
        try:
            import tensorflow  # noqa: F401
            self._keras_available = True
        except Exception:
            self._keras_available = False
        return self._keras_available

    def _train_keras(self, frame: pd.DataFrame) -> None:
        from sklearn.preprocessing import StandardScaler

        data = frame.copy()
        data["Target"] = (data["Realized Volatility"].shift(-1) > data["Realized Volatility"]).astype(int)
        data = data.dropna()
        scaler = StandardScaler()
        scaled = scaler.fit_transform(data[FEATURE_COLS])
        seq = self._sequence_length
        X, y = [], []
        for i in range(seq, len(data)):
            X.append(scaled[i - seq : i])
            y.append(int(data["Target"].iloc[i]))
        X_arr = np.asarray(X, dtype=np.float32)
        y_arr = np.asarray(y, dtype=np.float32)
        if len(X_arr) < 40:
            self._model = None
            return

        split = int(len(X_arr) * 0.8)
        X_train, X_test = X_arr[:split], X_arr[split:]
        y_train, y_test = y_arr[:split], y_arr[split:]
        model = self._algo.build((seq, X_arr.shape[2]))
        model.fit(
            X_train,
            y_train,
            epochs=self._algo.epochs,
            batch_size=self._algo.batch_size,
            verbose=0,
        )
        _, acc = model.evaluate(X_test, y_test, verbose=0)
        if float(acc) < self._min_accuracy:
            self._model = None
            return
        self._model = ("keras", model, scaler)

    def _forecast_vol_up(self) -> bool | None:
        '''True = rising vol (enter), False = falling (exit), None = no model.'''
        if self._model is None:
            self._maybe_train(force=True)
        if self._model is None:
            return None

        kind = self._model[0]
        if kind == "keras":
            _, model, scaler = self._model
            frame = self._feature_frame()
            if frame is None:
                return None
            scaled = scaler.transform(frame[FEATURE_COLS])
            seq = self._sequence_length
            if len(scaled) < seq:
                return None
            latest = np.expand_dims(scaled[-seq:], axis=0)
            pred = float(model.predict(latest, verbose=0)[0][0])
            return pred > 0.5

        frame = self._feature_frame()
        if frame is None:
            return None
        vol = frame["Realized Volatility"]
        vol_ratio = frame["Volume Ratio"]
        # Rising vol OR elevated volume confirms a premium-rich PCS entry proxy
        rising = bool(vol.iloc[-1] > vol.iloc[-10:].mean())
        heavy = bool(vol_ratio.iloc[-1] > 1.1)
        return rising or heavy
