import sys
import numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import pandas_ta as ta

WINDOW_LSTM = 60
NORM_WINDOW = 200

# 5 features originales + 5 features nuevas
FEATURE_COLS = [
    # ── originales ────────────────────────────────────────────────────
    "log_return",        # retorno logarítmico vela a vela
    "volatilidad",       # std rolling 20 del log_return
    "rsi",               # RSI-14
    "macd_signal",       # línea de señal del MACD
    "dist_sma50",        # distancia % al SMA50
    # ── nuevas ────────────────────────────────────────────────────────
    "hora_seno",         # sin(2π × hora_UTC / 24) — captura ciclo diario
    "hora_coseno",       # cos(2π × hora_UTC / 24)
    "dia_semana",        # 0=lunes … 4=viernes (sin datos de finde en futuros)
    "volumen_relativo",  # volumen / MA20(volumen) — actividad relativa
    "dist_vwap",         # (close - VWAP_diario) / close
]


def calcular_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calcula 10 features y las normaliza con z-score rolling de NORM_WINDOW
    períodos. Evita fuga de información: la normalización de t solo usa
    datos hasta t.

    El df debe tener columnas: close (mínimo); high, low, volume (para las
    features nuevas). Si faltan, esas features se rellenan con 0.

    Retorna DataFrame con columnas FEATURE_COLS, NaNs iniciales incluidos.
    """
    df = df.copy()
    close = df["close"]

    # ── features originales ───────────────────────────────────────────────────
    df["log_return"]  = np.log(close / close.shift(1))
    df["volatilidad"]  = df["log_return"].rolling(20).std()
    df["rsi"]          = ta.rsi(close, length=14)

    macd_raw          = ta.macd(close, fast=12, slow=26, signal=9)
    df["macd_signal"]  = macd_raw["MACDs_12_26_9"]

    sma50             = ta.sma(close, length=50)
    df["dist_sma50"]  = (close - sma50) / sma50 * 100

    # ── features de tiempo (del índice datetime) ──────────────────────────────
    idx = df.index
    # Normalizar índice a UTC si es tz-aware, o usarlo tal cual si ya es naive
    try:
        hora = idx.tz_convert("UTC").hour if idx.tzinfo is not None else idx.hour
        dow  = idx.tz_convert("UTC").dayofweek if idx.tzinfo is not None else idx.dayofweek
    except Exception:
        hora = idx.hour
        dow  = idx.dayofweek

    df["hora_seno"]   = np.sin(2 * np.pi * hora / 24)
    df["hora_coseno"] = np.cos(2 * np.pi * hora / 24)
    # Clamp a 0-4 por si acaso hay sábado/domingo residual en datos overnight
    df["dia_semana"]  = np.clip(dow, 0, 4).astype(float)

    # ── volumen relativo ──────────────────────────────────────────────────────
    if "volume" in df.columns and df["volume"].sum() > 0:
        vol_ma20 = df["volume"].rolling(20).mean()
        df["volumen_relativo"] = df["volume"] / (vol_ma20 + 1e-8)
    else:
        df["volumen_relativo"] = 0.0

    # ── VWAP diario acumulado ─────────────────────────────────────────────────
    if all(c in df.columns for c in ("high", "low", "volume")):
        tp         = (df["high"] + df["low"] + close) / 3
        tp_vol     = tp * df["volume"]
        # Agrupar por día UTC para reiniciar el VWAP cada sesión
        try:
            day_key    = df.index.floor("D")
        except Exception:
            day_key    = pd.to_datetime(df.index).floor("D")
        cum_tp_vol = tp_vol.groupby(day_key).cumsum()
        cum_vol    = df["volume"].groupby(day_key).cumsum()
        vwap       = cum_tp_vol / (cum_vol + 1e-8)
        df["dist_vwap"] = (close - vwap) / (close + 1e-8)
    else:
        df["dist_vwap"] = 0.0

    # ── Z-score rolling (sin look-ahead) ─────────────────────────────────────
    for col in FEATURE_COLS:
        roll_mean      = df[col].rolling(NORM_WINDOW).mean()
        roll_std       = df[col].rolling(NORM_WINDOW).std()
        df[f"{col}_z"] = (df[col] - roll_mean) / (roll_std + 1e-8)

    z_cols = [f"{c}_z" for c in FEATURE_COLS]
    result = df[z_cols].copy()
    result.columns = FEATURE_COLS
    return result
