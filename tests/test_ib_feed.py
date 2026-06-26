"""Tests del feed de precio IB: guarda de obsolescencia y rotación de clientId.

Ambas piezas son lógica pura (no requieren IB Gateway):
  - obtener_precio() devuelve None si el último tick es viejo → el consumidor cae a
    yfinance en vez de operar sobre un feed IB congelado.
  - _siguiente_client_id() rota el id para que una reconexión inmediata no reutilice el
    clientId no liberado por IB Gateway (causa del 'API connection failed: TimeoutError').
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ib_connector import _PRECIO_MAX_EDAD_S, IBConnector


def test_siguiente_client_id_rota():
    assert IBConnector._siguiente_client_id(1) == 2
    assert IBConnector._siguiente_client_id(500) == 501
    assert IBConnector._siguiente_client_id(998) == 999


def test_siguiente_client_id_envuelve_en_999():
    assert IBConnector._siguiente_client_id(999) == 1  # no se sale del rango 1..999


def test_obtener_precio_sin_tick_es_none():
    c = IBConnector()
    assert c.obtener_precio() is None  # nunca llegó un precio


def test_obtener_precio_fresco_devuelve_valor():
    c = IBConnector()
    c._precio_cache = 30000.0
    c._precio_ts = time.monotonic()
    assert c.obtener_precio() == 30000.0


def test_obtener_precio_stale_es_none():
    c = IBConnector()
    c._precio_cache = 30000.0
    c._precio_ts = time.monotonic() - (_PRECIO_MAX_EDAD_S + 5)  # más viejo que el umbral
    assert c.obtener_precio() is None  # feed congelado → cae a yfinance


if __name__ == "__main__":
    test_siguiente_client_id_rota()
    test_siguiente_client_id_envuelve_en_999()
    test_obtener_precio_sin_tick_es_none()
    test_obtener_precio_fresco_devuelve_valor()
    test_obtener_precio_stale_es_none()
    print("OK")
