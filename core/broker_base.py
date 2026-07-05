"""Capa de abstracción de broker para ATLAS.

ATLAS no debe acoplarse a un broker concreto. `BrokerConnector` define el contrato
mínimo que el motor (BackgroundEngine) necesita; cualquier broker que lo implemente
(Interactive Brokers hoy; Tradovate/Alpaca/etc. mañana) es intercambiable sin tocar el
motor. `crear_broker(broker_cfg)` es la única puerta: despacha por `broker.tipo` del
config y devuelve el conector adecuado (o None si el tipo es "simulado" o falla).

Diseño:
  - El contrato es un Protocol (duck-typing): no obliga a heredar, solo a cumplir la
    forma. IBConnector ya lo cumple sin cambios.
  - La factory importa cada conector de forma perezosa, así un despliegue "simulado" o
    con otro broker no necesita tener instalado ib_insync.
  - Las unidades de cantidad/símbolo son las del broker (contratos de futuros para IB);
    la traducción de símbolos vive en cada conector, no aquí.
"""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

logger = logging.getLogger("ATLAS")

# Tipos de broker que llevan ejecución real/paper sobre un conector. El resto
# ("simulado" u omitido) corre sin broker: precio por yfinance y fills simulados.
TIPOS_CON_CONECTOR = ("ib_paper", "ib_real")


@runtime_checkable
class BrokerConnector(Protocol):
    """Contrato mínimo que BackgroundEngine espera de un broker.

    Convenciones compartidas por todos los conectores:
      - `direccion` es "BUY" o "SELL" (case-insensitive).
      - `obtener_precio` devuelve None si no hay precio fresco → el consumidor cae a
        yfinance en vez de operar sobre un feed congelado.
      - los métodos no lanzan hacia el motor: ante error de broker, loguean y devuelven
        un valor benigno (None / [] / 0.0 / False) para que el ciclo no se caiga.
    """

    def conectar(self, reintentos: int = 2, espera_retry: int = 18) -> bool:
        """Establece la conexión y deja el feed de precio corriendo. True si conectó."""
        ...

    def desconectar(self) -> None:
        """Cierra la conexión y libera recursos."""
        ...

    @property
    def conectado(self) -> bool:
        """True si la conexión está viva ahora mismo."""
        ...

    def obtener_precio(self, symbol: str = "MNQ") -> float | None:
        """Último precio fresco del símbolo, o None si no hay feed vivo."""
        ...

    def colocar_orden(self, direccion: str, cantidad: int = 1, symbol: str = "MNQ") -> int | None:
        """Coloca una orden de mercado BUY/SELL. Devuelve un id de orden o None."""
        ...

    def verificar_fill(self, order_id: int) -> dict | None:
        """Estado de ejecución de una orden, o None si no se pudo consultar."""
        ...

    def cancelar_orden(self, order_id: int) -> None:
        """Cancela una orden pendiente (best-effort)."""
        ...

    def obtener_posiciones(self) -> list[dict]:
        """Posiciones abiertas en la cuenta (lista vacía si ninguna o error)."""
        ...

    def obtener_pnl(self) -> dict:
        """P&L de la cuenta (dict vacío si no disponible)."""
        ...

    def saldo_cuenta(self) -> float:
        """Saldo/valor neto de la cuenta (0.0 si no disponible)."""
        ...


def crear_broker(broker_cfg: dict) -> BrokerConnector | None:
    """Construye el conector de broker según `broker_cfg` (la sección `broker` del
    config) y lo devuelve SIN conectar todavía. Devuelve None si el tipo es "simulado",
    desconocido, o si el conector no se pudo construir (el motor cae a modo simulado).

    Para añadir un broker nuevo: implementa BrokerConnector y añade su rama aquí.
    """
    tipo = (broker_cfg or {}).get("tipo", "simulado")

    if tipo not in TIPOS_CON_CONECTOR:
        if tipo != "simulado":
            logger.warning("crear_broker: tipo de broker desconocido '%s' — modo simulado", tipo)
        return None

    try:
        if tipo in ("ib_paper", "ib_real"):
            from core.ib_connector import IBConnector

            return IBConnector(
                host=broker_cfg.get("host", "127.0.0.1"),
                puerto=int(broker_cfg.get("puerto", 4002)),
                cuenta=broker_cfg.get("cuenta", ""),
            )
    except Exception as exc:
        logger.warning("crear_broker: no se pudo construir el broker '%s': %s", tipo, exc)
        return None

    return None
