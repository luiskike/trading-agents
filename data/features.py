import sys
import numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas_ta as ta

WINDOW_LSTM = 60
NORM_WINDOW = 200
FEATURE_COLS = ["log_return", "volatilidad", "rsi", "macd_signal", "dist_sma50"]


def calcular_features(df):
    """
    Calcula 5 features y las normaliza con z-score rolling de NORM_WINDOW períodos.
    Evita fuga de información: la normalización de t solo usa datos hasta t.
    Requiere al menos NORM_WINDOW + WINDOW_LSTM filas para producir resultados útiles.
    Retorna DataFrame con columnas FEATURE_COLS, NaNs iniciales incluidos (llamar .dropna()).
    """
    df = df.copy()
    close = df["close"]

    df["log_return"]  = np.log(close / close.shift(1))
    df["volatilidad"]  = df["log_return"].rolling(20).std()
    df["rsi"]          = ta.rsi(close, length=14)

    macd_raw          = ta.macd(close, fast=12, slow=26, signal=9)
    df["macd_signal"]  = macd_raw["MACDs_12_26_9"]

    sma50             = ta.sma(close, length=50)
    df["dist_sma50"]  = (close - sma50) / sma50 * 100

    # Z-score rolling — sin look-ahead
    for col in FEATURE_COLS:
        roll_mean       = df[col].rolling(NORM_WINDOW).mean()
        roll_std        = df[col].rolling(NORM_WINDOW).std()
        df[f"{col}_z"]  = (df[col] - roll_mean) / (roll_std + 1e-8)

    z_cols = [f"{c}_z" for c in FEATURE_COLS]
    result = df[z_cols].copy()
    result.columns = FEATURE_COLS
    return result
