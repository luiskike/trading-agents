"""CorrelacionAgent — detecta presión macro bajista via SP500, DXY y TNX."""
import logging
import time
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase
from data.yfinance_loader import yf_download_seguro

logger = logging.getLogger("ATLAS")

_DEFAULT = {
    "sp500_cambio":   0.0,
    "dxy_cambio":     0.0,
    "tnx_cambio":     0.0,
    "presion_bajista": 0,
    "alerta_macro":   False,
    "resumen":        "Sin datos macro",
}
_CACHE_TTL = 300  # 5 minutos — evitar una descarga por ciclo

# yfinance ha dado de baja el símbolo del USD dos veces sin aviso
# (DX-Y.NYB → DX=F el 2026-06-05, y DX=F "possibly delisted" el 2026-06-08 —
# típico de tickers "=F": apuntan a un contrato de futuros que expira y deja
# de resolver). UUP es un ETF (no expira) que sigue al dólar como respaldo.
_DXY_CANDIDATOS = ("DX-Y.NYB", "UUP")


def _descargar_dxy():
    """Prueba los símbolos del USD en orden hasta obtener datos válidos."""
    for sym in _DXY_CANDIDATOS:
        df = yf_download_seguro(sym, timeout=7, period="1d", interval="5m",
                                progress=False, auto_adjust=True)
        if df is not None and not df.empty:
            return df
    return None


def _cambio_dia(df) -> float:
    """Retorna (último_close - primer_close) / primer_close × 100."""
    if df is None or df.empty:
        return 0.0
    try:
        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df = df.copy()
            df.columns = df.columns.get_level_values(0)
        closes = df["Close"].dropna()
        if len(closes) < 2:
            return 0.0
        return round((float(closes.iloc[-1]) - float(closes.iloc[0]))
                     / float(closes.iloc[0]) * 100, 3)
    except Exception:
        return 0.0


class CorrelacionAgent(AgentBase):
    # Cache a nivel de clase: instancias nuevas en cada ciclo comparten el resultado
    _cache_ts:   float | None = None
    _cache_data: dict  | None = None

    def __init__(self):
        super().__init__("CorrelacionAgent")

    def analizar(self) -> dict:
        # Devolver caché si está fresco
        if (CorrelacionAgent._cache_ts is not None and
                time.monotonic() - CorrelacionAgent._cache_ts < _CACHE_TTL):
            return dict(CorrelacionAgent._cache_data)

        try:
            sp500_df = yf_download_seguro("^GSPC",    timeout=7,
                                          period="1d", interval="5m",
                                          progress=False, auto_adjust=True)
            dxy_df   = _descargar_dxy()
            tnx_df   = yf_download_seguro("^TNX",     timeout=7,
                                          period="1d", interval="5m",
                                          progress=False, auto_adjust=True)

            sp500 = _cambio_dia(sp500_df)
            dxy   = _cambio_dia(dxy_df)
            tnx   = _cambio_dia(tnx_df)

            # Presión bajista acumulada (máx 4)
            presion = 0
            if   sp500 < -1.0: presion += 2
            elif sp500 < -0.5: presion += 1
            if dxy > 0.5:      presion += 1
            if tnx > 0.3:      presion += 1

            alerta = presion >= 2

            if presion >= 3:
                resumen = (f"Presión macro fuerte ({presion}/4): "
                           f"SP500 {sp500:+.1f}%  DXY {dxy:+.1f}%  TNX {tnx:+.1f}%")
            elif presion >= 2:
                resumen = (f"Presión macro moderada ({presion}/4): "
                           f"SP500 {sp500:+.1f}%  DXY {dxy:+.1f}%")
            else:
                resumen = f"Macro neutral: SP500 {sp500:+.1f}%"

            output = {
                "sp500_cambio":    sp500,
                "dxy_cambio":      dxy,
                "tnx_cambio":      tnx,
                "presion_bajista": presion,
                "alerta_macro":    alerta,
                "resumen":         resumen,
            }

        except Exception as exc:
            logger.warning("CorrelacionAgent.analizar: %s", exc)
            output = dict(_DEFAULT)

        self.guardar_output(output, 1.0 if not output["alerta_macro"] else 0.0)
        CorrelacionAgent._cache_ts   = time.monotonic()
        CorrelacionAgent._cache_data = output
        return output
