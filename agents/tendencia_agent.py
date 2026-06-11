"""TendenciaAgent — detecta tendencia en múltiples timeframes mediante EMA9/EMA21."""
import logging
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
from agents.base import AgentBase
from data.db import connect

logger = logging.getLogger("ATLAS")

_DEFAULT = {
    "tendencia_1m":  "NEUTRAL",
    "tendencia_15m": "NEUTRAL",
    "tendencia_1h":  "NEUTRAL",
    "consenso":      "NEUTRAL",
    "fuerza":        0.0,
}


def _ema_last(series: pd.Series, span: int) -> float:
    if series.empty:
        return 0.0
    return float(series.ewm(span=span, adjust=False).mean().iloc[-1])


def _classify(ema9: float, ema21: float) -> str:
    if ema21 == 0:
        return "NEUTRAL"
    diff_pct = (ema9 - ema21) / ema21
    if abs(diff_pct) < 0.001:  # diferencia < 0.1% → NEUTRAL
        return "NEUTRAL"
    return "ALCISTA" if diff_pct > 0 else "BAJISTA"


class TendenciaAgent(AgentBase):
    def __init__(self):
        super().__init__("TendenciaAgent")

    def _leer_velas(self, interval: str, n: int) -> pd.Series:
        with connect() as conn:
            rows = conn.execute(
                "SELECT timestamp, close FROM market_data "
                "WHERE interval=? ORDER BY timestamp DESC LIMIT ?",
                (interval, n),
            ).fetchall()
        if not rows:
            return pd.Series(dtype=float)
        rows = rows[::-1]  # orden cronológico
        idx  = pd.to_datetime([r[0] for r in rows])
        vals = [float(r[1]) for r in rows]
        return pd.Series(vals, index=idx)

    def analizar(self) -> dict:
        try:
            # 1m: leer 200 velas para tener margen en el resample a 15m
            close_1m = self._leer_velas("1m", 200)
            if close_1m.empty:
                self.guardar_output(_DEFAULT, 0.0)
                return dict(_DEFAULT)

            # Tendencia 1m — últimas 60 velas
            s1m      = close_1m.iloc[-60:]
            tend_1m  = _classify(_ema_last(s1m, 9), _ema_last(s1m, 21))

            # Tendencia 15m — resample de 1m
            close_15m = close_1m.resample("15min").last().dropna()
            tend_15m  = _classify(_ema_last(close_15m, 9), _ema_last(close_15m, 21))

            # Tendencia 1h — últimas 25 velas del intervalo 1h, completadas con
            # una vela sintética de la hora en curso (resample de 1m). La vela
            # 1h "real" solo se inserta una vez por hora y queda congelada el
            # resto de la hora — la sintética la mantiene al día sin llamadas
            # extra a yfinance.
            close_1h_db    = self._leer_velas("1h", 25)
            close_1h_synth = close_1m.resample("1h").last().dropna()
            close_1h = pd.concat([close_1h_db, close_1h_synth])
            close_1h = close_1h[~close_1h.index.duplicated(keep="last")].sort_index().iloc[-25:]
            if not close_1h.empty:
                tend_1h = _classify(_ema_last(close_1h, 9), _ema_last(close_1h, 21))
            else:
                tend_1h = "NEUTRAL"

            # Consenso y fuerza
            alcistas = sum(1 for t in (tend_1m, tend_15m, tend_1h) if t == "ALCISTA")
            bajistas = sum(1 for t in (tend_1m, tend_15m, tend_1h) if t == "BAJISTA")

            if alcistas == 3:
                consenso, fuerza = "ALCISTA", 0.9
            elif bajistas == 3:
                consenso, fuerza = "BAJISTA", 0.9
            elif alcistas == 2:
                consenso, fuerza = "ALCISTA", 0.6
            elif bajistas == 2:
                consenso, fuerza = "BAJISTA", 0.6
            elif alcistas == 0 and bajistas == 0:
                consenso, fuerza = "NEUTRAL", 0.0
            else:
                # 1/3 timeframes con dirección: 1h tiene más peso por ser el marco dominante
                fuerza = 0.3 if tend_1h != "NEUTRAL" else 0.1
                consenso = "MIXTO"

            output = {
                "tendencia_1m":  tend_1m,
                "tendencia_15m": tend_15m,
                "tendencia_1h":  tend_1h,
                "consenso":      consenso,
                "fuerza":        round(fuerza, 2),
            }
            self.guardar_output(output, fuerza)
            return output

        except Exception as exc:
            logger.warning("TendenciaAgent.analizar: %s", exc)
            self.guardar_output(_DEFAULT, 0.0)
            return dict(_DEFAULT)
