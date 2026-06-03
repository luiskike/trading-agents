"""VolumenAgent — confirma señales con análisis de volumen real."""
import logging
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase
from data.db import connect

logger = logging.getLogger("ATLAS")

_DEFAULT = {
    "volumen_relativo":      1.0,
    "volumen_actual":        0,
    "volumen_promedio_20":   0,
    "cambio_precio_5m":      0.0,
    "cambio_precio_15m":     0.0,
    "confirmacion":          "NEUTRAL",
    "no_comprar":            False,
    "no_vender":             False,
    "movimiento_sospechoso": False,
}


class VolumenAgent(AgentBase):
    def __init__(self):
        super().__init__("VolumenAgent")

    def analizar(self) -> dict:
        try:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT timestamp, close, volume FROM market_data "
                    "WHERE interval='1m' ORDER BY timestamp DESC LIMIT 60"
                ).fetchall()

            if len(rows) < 20:
                self.guardar_output(_DEFAULT, 0.5)
                return dict(_DEFAULT)

            rows = rows[::-1]  # orden cronológico
            closes  = [float(r[1]) for r in rows]
            volumes = [float(r[2]) for r in rows if r[2] is not None]

            volumen_actual     = volumes[-1] if volumes else 0
            volumen_promedio_20 = sum(volumes[-20:]) / 20 if len(volumes) >= 20 else 0

            if volumen_promedio_20 > 0:
                volumen_relativo = round(volumen_actual / volumen_promedio_20, 3)
            else:
                volumen_relativo = 1.0

            cambio_5m  = 0.0
            cambio_15m = 0.0
            if len(closes) >= 6:
                cambio_5m = (closes[-1] - closes[-6]) / closes[-6] * 100
            if len(closes) >= 16:
                cambio_15m = (closes[-1] - closes[-16]) / closes[-16] * 100

            # Determinar confirmación
            no_comprar = no_vender = movimiento_sospechoso = False

            if volumen_relativo > 1.5 and cambio_5m < -0.1:
                confirmacion = "BAJISTA_FUERTE"
                no_comprar   = True
            elif volumen_relativo > 1.5 and cambio_5m > 0.1:
                confirmacion = "ALCISTA_FUERTE"
                no_vender    = True
            elif volumen_relativo < 0.7:
                confirmacion         = "VOLUMEN_BAJO"
                movimiento_sospechoso = True
            else:
                confirmacion = "NEUTRAL"

            output = {
                "volumen_relativo":      round(volumen_relativo, 2),
                "volumen_actual":        int(volumen_actual),
                "volumen_promedio_20":   int(volumen_promedio_20),
                "cambio_precio_5m":      round(cambio_5m, 4),
                "cambio_precio_15m":     round(cambio_15m, 4),
                "confirmacion":          confirmacion,
                "no_comprar":            no_comprar,
                "no_vender":             no_vender,
                "movimiento_sospechoso": movimiento_sospechoso,
            }
            self.guardar_output(output, 0.5)
            return output

        except Exception as exc:
            logger.warning("VolumenAgent.analizar: %s", exc)
            self.guardar_output(_DEFAULT, 0.5)
            return dict(_DEFAULT)
