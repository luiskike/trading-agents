import sys
import numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import pandas_ta as ta

WINDOW_LSTM = 60
NORM_WINDOW = 200

# 10 features base + 4 features de momentum/tendencia
FEATURE_COLS = [
    # ── originales ────────────────────────────────────────────────────
    "log_return",        # retorno logarítmico vela a vela
    "volatilidad",       # std rolling 20 del log_return
    "rsi",               # RSI-14
    "macd_signal",       # línea de señal del MACD
    "dist_sma50",        # distancia % al SMA50
    # ── tiempo ────────────────────────────────────────────────────────
    "hora_seno",         # sin(2π × hora_UTC / 24) — captura ciclo diario
    "hora_coseno",       # cos(2π × hora_UTC / 24)
    "dia_semana",        # 0=lunes … 4=viernes (sin datos de finde en futuros)
    # ── volumen y precio ──────────────────────────────────────────────
    "volumen_relativo",  # volumen / MA20(volumen) — actividad relativa
    "dist_vwap",         # (close - VWAP_diario) / close
    # ── momentum y tendencia (nuevas) ─────────────────────────────────
    "macd_hist",         # MACD - señal: aceleración del momentum
    "bb_pos",            # posición en Bollinger Band 0=mín, 1=máx
    "adx",               # ADX-14 / 100: fuerza de tendencia normalizada
    "ema_ratio",         # EMA9/EMA21 - 1: positivo=alcista corto plazo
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

    # ── MACD histograma (aceleración del momentum) ────────────────────────────
    macd_raw2      = ta.macd(close, fast=12, slow=26, signal=9)
    df["macd_hist"] = macd_raw2["MACDh_12_26_9"]

    # ── Bollinger Band position (0=suelo, 1=techo) ───────────────────────────
    bb           = ta.bbands(close, length=20, std=2)
    df["bb_pos"] = bb["BBP_20_2.0_2.0"]   # percent B: ya normalizado 0-1

    # ── ADX — fuerza de tendencia (requiere high/low) ─────────────────────────
    if all(c in df.columns for c in ("high", "low")):
        adx_raw   = ta.adx(df["high"], df["low"], close, length=14)
        df["adx"] = adx_raw["ADX_14"] / 100.0
    else:
        df["adx"] = 0.0

    # ── EMA ratio (tendencia corto plazo) ─────────────────────────────────────
    ema9           = ta.ema(close, length=9)
    ema21          = ta.ema(close, length=21)
    df["ema_ratio"] = (ema9 / (ema21 + 1e-8)) - 1.0

    # ── Z-score rolling (sin look-ahead) ─────────────────────────────────────
    for col in FEATURE_COLS:
        roll_mean      = df[col].rolling(NORM_WINDOW).mean()
        roll_std       = df[col].rolling(NORM_WINDOW).std()
        df[f"{col}_z"] = (df[col] - roll_mean) / (roll_std + 1e-8)

    z_cols = [f"{c}_z" for c in FEATURE_COLS]
    result = df[z_cols].copy()
    result.columns = FEATURE_COLS
    return result
