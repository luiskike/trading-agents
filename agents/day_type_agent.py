"""DayTypeAgent — clasifica el tipo de día (BAJISTA/LATERAL/ALCISTA) desde temprano.

Usa gap de apertura, precio vs VWAP, SP500 pre-mercado y VIX para generar
un score que SignalAgent consume para bloquear BUY en días bajistas y
endurecer el umbral en días laterales.
"""
import logging
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from agents.base import AgentBase
from data.db import connect
from data.yfinance_loader import yf_download_seguro

logger = logging.getLogger("ATLAS")

_DEFAULT = {
    "day_type": "LATERAL",
    "score":    0,
    "gap_pct":  0.0,
    "precio_vs_vwap": "NEUTRAL",
    "sp500_sesgo":    "NEUTRAL",
    "vix_nivel":      "NORMAL",
    "razon":    "Sin datos suficientes",
}

_CACHE_TTL = 300   # refrescar SP500/VIX cada 5 min como MacroAgent con VIX


def _leer_velas(interval: str, n: int) -> pd.DataFrame:
    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, open, high, low, close, volume "
            "FROM market_data WHERE interval=? ORDER BY timestamp DESC LIMIT ?",
            (interval, n),
        ).fetchall()
    if not rows:
        return pd.DataFrame()
    rows = rows[::-1]
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp")
    return df


class DayTypeAgent(AgentBase):
    def __init__(self):
        super().__init__("DayTypeAgent")
        self._sp500_cache: tuple | None = None   # (cambio_pct, timestamp)
        self._vix_cache:   tuple | None = None   # (vix_valor, timestamp)

    def analizar(self) -> dict:
        try:
            return self._calcular()
        except Exception as exc:
            logger.warning("DayTypeAgent.analizar: %s", exc)
            self.guardar_output(_DEFAULT, 0.0)
            return dict(_DEFAULT)

    def _calcular(self) -> dict:
        score = 0
        razones = []

        # ── 1. Gap de apertura — 1h velas ─────────────────────────────────────
        df_1h = _leer_velas("1h", 50)
        gap_pct = 0.0
        if not df_1h.empty and len(df_1h) >= 2:
            # Prior day close = último close del día anterior
            ahora_utc = datetime.now(timezone.utc)
            fecha_hoy = ahora_utc.date()
            df_hoy  = df_1h[df_1h.index.date == fecha_hoy]
            df_ayer = df_1h[df_1h.index.date < fecha_hoy]

            if not df_ayer.empty and not df_hoy.empty:
                prior_close = float(df_ayer["close"].iloc[-1])
                open_hoy    = float(df_hoy["open"].iloc[0])
                if prior_close > 0:
                    gap_pct = (open_hoy - prior_close) / prior_close * 100

                if gap_pct < -0.3:
                    score -= 2
                    razones.append(f"gap bajista {gap_pct:.2f}%")
                elif gap_pct > 0.3:
                    score += 2
                    razones.append(f"gap alcista +{gap_pct:.2f}%")
                else:
                    razones.append(f"sin gap ({gap_pct:.2f}%)")

        # ── 2. Precio vs VWAP — velas 1m de hoy ───────────────────────────────
        precio_vs_vwap = "NEUTRAL"
        df_1m = _leer_velas("1m", 390)   # hasta 6.5h de sesión
        if not df_1m.empty:
            ahora_utc = datetime.now(timezone.utc)
            fecha_hoy = ahora_utc.date()
            df_sesion = df_1m[df_1m.index.date == fecha_hoy].copy()

            if len(df_sesion) >= 10:
                vol = df_sesion["volume"].replace(0, 1)  # evitar div/0
                vwap = (df_sesion["close"] * vol).cumsum() / vol.cumsum()
                precio_actual = float(df_sesion["close"].iloc[-1])
                vwap_actual   = float(vwap.iloc[-1])

                # Porcentaje de velas donde precio estuvo bajo/sobre el VWAP
                sobre_vwap = (df_sesion["close"] > vwap).sum()
                bajo_vwap  = (df_sesion["close"] < vwap).sum()
                total_velas = len(df_sesion)

                if bajo_vwap / total_velas > 0.65:
                    score -= 2
                    precio_vs_vwap = "BAJO_VWAP"
                    razones.append(f"precio bajo VWAP {bajo_vwap}/{total_velas} velas")
                elif sobre_vwap / total_velas > 0.65:
                    score += 2
                    precio_vs_vwap = "SOBRE_VWAP"
                    razones.append(f"precio sobre VWAP {sobre_vwap}/{total_velas} velas")
                else:
                    precio_vs_vwap = "CRUZANDO"
                    razones.append("precio oscila alrededor del VWAP")

        # ── 3. SP500 (caché 5 min, timeout 7s via yf_download_seguro) ────────────
        sp500_sesgo = "NEUTRAL"
        ahora_ts = datetime.now(timezone.utc).timestamp()
        _sp500_stale = (
            self._sp500_cache is None or
            ahora_ts - self._sp500_cache[1] > _CACHE_TTL
        )
        if _sp500_stale:
            try:
                spy = yf_download_seguro("SPY", timeout=7, period="2d",
                                         interval="1d", progress=False, auto_adjust=True)
                if spy is not None and len(spy) >= 2:
                    cols = spy.columns.get_level_values(0) if hasattr(spy.columns, "get_level_values") else spy.columns
                    close_col = "Close" if "Close" in cols else cols[-1]
                    closes = spy[close_col].dropna().values
                    if len(closes) >= 2:
                        cambio_pct = float((closes[-1] - closes[-2]) / closes[-2] * 100)
                        self._sp500_cache = (cambio_pct, ahora_ts)
            except Exception as exc:
                logger.debug("DayTypeAgent SP500: %s", exc)

        if self._sp500_cache is not None:
            cambio_pct = self._sp500_cache[0]
            if cambio_pct < -0.5:
                score -= 2
                sp500_sesgo = "BAJISTA"
                razones.append(f"SP500 {cambio_pct:+.1f}%")
            elif cambio_pct > 0.5:
                score += 2
                sp500_sesgo = "ALCISTA"
                razones.append(f"SP500 {cambio_pct:+.1f}%")
            else:
                razones.append(f"SP500 neutral ({cambio_pct:+.1f}%)")

        # ── 4. VIX (caché 5 min, timeout 7s via yf_download_seguro) ───────────
        vix_nivel = "NORMAL"
        _vix_stale = (
            self._vix_cache is None or
            ahora_ts - self._vix_cache[1] > _CACHE_TTL
        )
        if _vix_stale:
            try:
                vix_data = yf_download_seguro("^VIX", timeout=7, period="1d",
                                              interval="1d", progress=False, auto_adjust=True)
                if vix_data is not None and not vix_data.empty:
                    cols = vix_data.columns.get_level_values(0) if hasattr(vix_data.columns, "get_level_values") else vix_data.columns
                    close_col = "Close" if "Close" in cols else cols[-1]
                    vix_vals = vix_data[close_col].dropna()
                    if not vix_vals.empty:
                        self._vix_cache = (float(vix_vals.iloc[-1]), ahora_ts)
            except Exception as exc:
                logger.debug("DayTypeAgent VIX: %s", exc)

        if self._vix_cache is not None:
            vix_valor = self._vix_cache[0]
            if vix_valor > 25:
                score -= 2
                vix_nivel = "ALTO"
                razones.append(f"VIX={vix_valor:.1f} (miedo)")
            elif vix_valor < 15:
                score += 1
                vix_nivel = "BAJO"
                razones.append(f"VIX={vix_valor:.1f} (calma)")
            else:
                razones.append(f"VIX={vix_valor:.1f} (normal)")

        # ── Clasificación final ────────────────────────────────────────────────
        if score <= -3:
            day_type = "BAJISTA"
        elif score >= 3:
            day_type = "ALCISTA"
        else:
            day_type = "LATERAL"

        confianza = min(1.0, abs(score) / 8.0)
        razon = f"score={score} | " + " | ".join(razones) if razones else "sin señales"

        output = {
            "day_type":        day_type,
            "score":           score,
            "gap_pct":         round(gap_pct, 3),
            "precio_vs_vwap":  precio_vs_vwap,
            "sp500_sesgo":     sp500_sesgo,
            "vix_nivel":       vix_nivel,
            "razon":           razon,
        }
        self.guardar_output(output, confianza)
        logger.info("DayTypeAgent: %s (score=%d) — %s", day_type, score, razon)
        return output
