import sys
import yaml
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase

_cfg_path = Path(__file__).parent.parent / "config.yaml"

EASTERN = ZoneInfo("America/New_York")

# Ventanas horarias ET (hora_inicio_inclusive, hora_fin_exclusive)
MOMENTOS = [
    ("FUERA_HORARIO", 0.0,   9.5),   # 00:00 – 09:29
    ("APERTURA",      9.5,  10.5),   # 09:30 – 10:30
    ("MEDIA_MANANA",  10.5, 12.0),   # 10:30 – 12:00
    ("MEDIODIA",      12.0, 14.0),   # 12:00 – 14:00
    ("CIERRE",        14.0, 16.0),   # 14:00 – 16:00
    ("FUERA_HORARIO", 16.0, 24.0),   # 16:00 – 23:59
]

MOMENTO_CFG = {
    "FUERA_HORARIO": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.0,
        "advertencia":         "Fuera de horario RTH. No operar.",
        "explicacion":         "Mercado fuera del horario regular (antes de 09:30 o después de 16:00 ET). Sin liquidez institucional.",
    },
    "APERTURA": {
        "operar":              True,
        "estrategia_favorecida": "ORB",
        "multiplicador_peso":  2.0,
        "advertencia":         "Alta volatilidad en apertura. Usa stops amplios.",
        "explicacion":         "09:30-10:30 ET: el rango de apertura se forma. ORB tiene ventaja estadística aquí.",
    },
    "MEDIA_MANANA": {
        "operar":              True,
        "estrategia_favorecida": "VWAP",
        "multiplicador_peso":  1.5,
        "advertencia":         None,
        "explicacion":         "10:30-12:00 ET: mejor ventana del día. Tendencia establecida y volumen bueno.",
    },
    "MEDIODIA": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.3,
        "advertencia":         "Mediodía NY: volumen bajo, trampas frecuentes. No operar.",
        "explicacion":         "12:00-14:00 ET: volumen mínimo. Los market makers cazan stops. Espera.",
    },
    "CIERRE": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.3,
        "advertencia":         "Cerca del cierre. No abrir nuevas posiciones.",
        "explicacion":         "14:00-16:00 ET: mercado se prepara para cerrar. Cierra posiciones abiertas.",
    },
    "FIN_SEMANA": {
        "operar":              False,
        "estrategia_favorecida": None,
        "multiplicador_peso":  0.0,
        "advertencia":         "Mercado cerrado (fin de semana).",
        "explicacion":         "El CME está cerrado sábado y domingo.",
    },
}


def _hora_ny_decimal(dt_ny: datetime) -> float:
    return dt_ny.hour + dt_ny.minute / 60.0 + dt_ny.second / 3600.0


def _detectar_momento(hora_decimal: float) -> str:
    for nombre, inicio, fin in MOMENTOS:
        if inicio <= hora_decimal < fin:
            return nombre
    return "FUERA_HORARIO"


class SessionAgent(AgentBase):
    def __init__(self):
        super().__init__("SessionAgent")

    def analizar(self, df=None, _ahora_ny: datetime | None = None):
        """df es ignorado — el agente solo necesita la hora actual en ET."""
        ahora_ny     = _ahora_ny or datetime.now(EASTERN)
        hora_decimal = _hora_ny_decimal(ahora_ny)
        hora_str     = ahora_ny.strftime("%I:%M %p")
        dia_semana   = ahora_ny.weekday()  # 0=lunes, 5=sábado, 6=domingo

        # Fin de semana (independiente del modo)
        if dia_semana >= 5:
            output = {
                "momento":               "FIN_SEMANA",
                "hora_ny":               hora_str,
                "operar":                False,
                "estrategia_favorecida": None,
                "multiplicador_peso":    0.0,
                "advertencia":           "Mercado cerrado (fin de semana).",
                "explicacion":           "El CME está cerrado sábado y domingo.",
            }
            self.guardar_output(output, 0.0)
            return output

        momento = _detectar_momento(hora_decimal)
        cfg     = MOMENTO_CFG[momento]

        _cfg             = yaml.safe_load(_cfg_path.read_text())
        session_activo   = _cfg.get("sistema", {}).get("session_agent_activo", True)

        # En modo aprendizaje se reporta el momento real pero sin bloquear entradas
        operar = True if not session_activo else cfg["operar"]

        output = {
            "momento":               momento,
            "hora_ny":               hora_str,
            "operar":                operar,
            "estrategia_favorecida": cfg["estrategia_favorecida"],
            "multiplicador_peso":    cfg["multiplicador_peso"] if session_activo else 1.5,
            "advertencia":           None if not session_activo else cfg["advertencia"],
            "explicacion":           (
                f"Modo aprendizaje — sin restricciones de horario ({momento} {hora_str} ET)"
                if not session_activo else cfg["explicacion"]
            ),
        }
        confianza = 1.0 if operar else 0.0
        self.guardar_output(output, confianza)
        return output
