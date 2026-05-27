import sys
import yaml
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytz
from agents.base import AgentBase

_cfg_path = Path(__file__).parent.parent / "config.yaml"

EASTERN = pytz.timezone("America/New_York")

# (hora_inicio_inclusive, hora_fin_exclusive) en ET decimal
MOMENTOS = [
    ("PRE_MARKET",   0.0,   9.5),
    ("APERTURA",     9.5,  11.0),
    ("MEDIA_MANANA", 11.0, 12.0),
    ("ALMUERZO_NY",  12.0, 13.5),
    ("TARDE",        13.5, 15.0),
    ("CIERRE",       15.0, 24.0),
]

MOMENTO_CFG = {
    "PRE_MARKET": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.5,
        "advertencia":         "Pre-market: volumen bajo, movimientos impredecibles. Observa, no operes.",
        "explicacion":         "Antes de las 9:30am NY el mercado tiene poca liquidez. Las señales son poco confiables.",
    },
    "APERTURA": {
        "operar":              True,
        "estrategia_favorecida": "ORB",
        "multiplicador_peso":  2.0,
        "advertencia":         "Alta volatilidad en apertura. Usa stops amplios.",
        "explicacion":         "9:30-11:00am NY: el rango de apertura se forma. ORB tiene ventaja estadística aquí. La volatilidad es alta — normal.",
    },
    "MEDIA_MANANA": {
        "operar":              True,
        "estrategia_favorecida": "VWAP",
        "multiplicador_peso":  1.5,
        "advertencia":         None,
        "explicacion":         "11:00-12:00pm NY: la mejor ventana del día. La tendencia está establecida y el volumen es bueno. VWAP tiene ventaja estadística.",
    },
    "ALMUERZO_NY": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.3,
        "advertencia":         "ALMUERZO NY: NO OPERAR. Volumen bajo, trampas frecuentes. Espera la tarde.",
        "explicacion":         "12:00-1:30pm NY: el volumen cae al mínimo. Los movimientos son ruido. Los market makers 'cazan' stops. Espera.",
    },
    "TARDE": {
        "operar":              True,
        "estrategia_favorecida": "VWAP",
        "multiplicador_peso":  1.2,
        "advertencia":         "Cierra posiciones antes de las 3pm NY.",
        "explicacion":         "1:30-3:00pm NY: el volumen regresa. El precio tiende a volver al VWAP antes del cierre. Preferible no abrir nuevas posiciones después de 2:45pm.",
    },
    "CIERRE": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.0,
        "advertencia":         "Sesión RTH cerrada. No abrir nuevas operaciones.",
        "explicacion":         "Después de las 3pm NY la sesión regular termina. Cierra cualquier posición abierta.",
    },
}


def _hora_ny_decimal(dt_ny: datetime) -> float:
    return dt_ny.hour + dt_ny.minute / 60.0 + dt_ny.second / 3600.0


def _detectar_momento(hora_decimal: float) -> str:
    for nombre, inicio, fin in MOMENTOS:
        if inicio <= hora_decimal < fin:
            return nombre
    return "CIERRE"


class SessionAgent(AgentBase):
    def __init__(self):
        super().__init__("SessionAgent")

    def analizar(self, df=None, _ahora_ny: datetime | None = None):
        """df es ignorado — el agente solo necesita la hora actual."""
        _cfg = yaml.safe_load(_cfg_path.read_text())
        if not _cfg.get("sistema", {}).get("session_agent_activo", True):
            output = {
                "momento":               "MEDIA_MANANA",
                "hora_ny":               "N/A",
                "operar":                True,
                "estrategia_favorecida": "VWAP",
                "multiplicador_peso":    1.5,
                "advertencia":           None,
                "explicacion":           "Modo aprendizaje activo — sin restricciones de horario",
            }
            self.guardar_output(output, 1.0)
            return output

        ahora_ny = _ahora_ny or datetime.now(EASTERN)
        hora_decimal = _hora_ny_decimal(ahora_ny)
        hora_str     = ahora_ny.strftime("%I:%M %p")
        dia_semana   = ahora_ny.weekday()  # 0=lunes, 5=sábado, 6=domingo

        # Fin de semana
        if dia_semana >= 5:
            output = {
                "momento":              "FIN_SEMANA",
                "hora_ny":              hora_str,
                "operar":               False,
                "estrategia_favorecida": None,
                "multiplicador_peso":   0.0,
                "advertencia":          "Mercado cerrado (fin de semana).",
                "explicacion":          "El CME está cerrado sábado y domingo. No hay datos en tiempo real.",
            }
            self.guardar_output(output, 0.0)
            return output

        momento = _detectar_momento(hora_decimal)
        cfg     = MOMENTO_CFG[momento]

        output = {
            "momento":              momento,
            "hora_ny":              hora_str,
            "operar":               cfg["operar"],
            "estrategia_favorecida": cfg["estrategia_favorecida"],
            "multiplicador_peso":   cfg["multiplicador_peso"],
            "advertencia":          cfg["advertencia"],
            "explicacion":          cfg["explicacion"],
        }
        confianza = 1.0 if cfg["operar"] else 0.0
        self.guardar_output(output, confianza)
        return output
