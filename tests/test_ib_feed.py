"""Tests del feed de precio IB: guarda de obsolescencia y rotación de clientId.

Ambas piezas son lógica pura (no requieren IB Gateway):
  - obtener_precio() devuelve None si el último tick es viejo → el consumidor cae a
    yfinance en vez de operar sobre un feed IB congelado.
  - _siguiente_client_id() rota el id para que una reconexión inmediata no reutilice el
    clientId no liberado por IB Gateway (causa del 'API connection failed: TimeoutError').
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ib_connector import _PRECIO_MAX_EDAD_S, IBConnector, _precio_valido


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


def test_precio_valido_filtra_invalidos():
    assert _precio_valido(30000.0) == 30000.0
    assert _precio_valido(None) is None
    assert _precio_valido(0) is None
    assert _precio_valido(-5) is None
    assert _precio_valido(float("nan")) is None


# ── Supervisor auto-sanable de _price_poll ──────────────────────────────────────


class _FakeTicker:
    def __init__(self, last):
        self.last = last
        self.close = None
        self.bid = None


class _FakeIB:
    """IB falso: cuenta cuántas veces se suscribe y cuándo se 'cae' la conexión.

    - conectado_hasta: nº de comprobaciones isConnected() True antes de devolver False.
    - fallar_en_suscripcion_n: en esa nº de suscripción, reqMktData lanza (simula que el
      polling cae con la conexión aún viva → debe re-suscribir).
    """

    def __init__(self, conectado_hasta, fallar_en_suscripcion_n=None):
        self._restantes = conectado_hasta
        self._fallar_en = fallar_en_suscripcion_n
        self.suscripciones = 0

    def isConnected(self):
        if self._restantes <= 0:
            return False
        self._restantes -= 1
        return True

    def reqMktData(self, *_a, **_k):
        self.suscripciones += 1
        if self._fallar_en == self.suscripciones:
            raise RuntimeError("ticker muerto")
        return _FakeTicker(last=30000.0)


def _run_poll(fake_ib):
    c = IBConnector()
    c._ib = fake_ib
    # acelera el test: sin sleeps reales
    import core.ib_connector as mod

    orig_sleep = mod.asyncio.sleep

    async def _no_sleep(_s):
        return None

    mod.asyncio.sleep = _no_sleep
    try:
        asyncio.run(c._price_poll(contrato=object()))
    finally:
        mod.asyncio.sleep = orig_sleep
    return c


def test_price_poll_termina_si_conexion_cae():
    fake = _FakeIB(conectado_hasta=3)  # se cae tras unas vueltas
    c = _run_poll(fake)
    assert fake.suscripciones == 1  # una sola suscripción, sin re-suscribir
    assert c._precio_cache == 30000.0  # llegó a poblar el precio


def test_price_poll_resuscribe_si_falla_con_conexion_viva():
    # La 1ª suscripción falla (ticker muerto) pero la conexión sigue viva → re-suscribe.
    fake = _FakeIB(conectado_hasta=4, fallar_en_suscripcion_n=1)
    c = _run_poll(fake)
    assert fake.suscripciones >= 2  # re-suscribió en vez de morir en silencio
    assert c._precio_cache == 30000.0  # tras re-suscribir, vuelve a poblar el precio


if __name__ == "__main__":
    test_siguiente_client_id_rota()
    test_siguiente_client_id_envuelve_en_999()
    test_obtener_precio_sin_tick_es_none()
    test_obtener_precio_fresco_devuelve_valor()
    test_obtener_precio_stale_es_none()
    test_precio_valido_filtra_invalidos()
    test_price_poll_termina_si_conexion_cae()
    test_price_poll_resuscribe_si_falla_con_conexion_viva()
    print("OK")
