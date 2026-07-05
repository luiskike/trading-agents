"""Tests de la capa de abstracción de broker (broker_base).

Verifican el contrato del Protocol y el despacho de la factory por broker.tipo, sin
necesitar IB Gateway ni instanciar conectores reales.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.broker_base import TIPOS_CON_CONECTOR, BrokerConnector, crear_broker


def test_factory_simulado_devuelve_none():
    assert crear_broker({"tipo": "simulado"}) is None
    assert crear_broker({}) is None  # tipo ausente → simulado
    assert crear_broker(None) is None


def test_factory_tipo_desconocido_devuelve_none():
    assert crear_broker({"tipo": "no_existe"}) is None


def test_factory_ib_construye_conector_sin_conectar():
    # ib_paper debe construir un IBConnector (no conecta hasta llamar .conectar()).
    broker = crear_broker({"tipo": "ib_paper", "puerto": 4002, "cuenta": "DU1234567"})
    assert broker is not None
    assert isinstance(broker, BrokerConnector)  # cumple el Protocol runtime_checkable
    assert broker.conectado is False  # construido pero sin conexión


def test_ib_connector_cumple_protocolo():
    from core.ib_connector import IBConnector

    assert isinstance(IBConnector(), BrokerConnector)


def test_tipos_con_conector_incluye_ib():
    assert "ib_paper" in TIPOS_CON_CONECTOR
    assert "ib_real" in TIPOS_CON_CONECTOR
    assert "simulado" not in TIPOS_CON_CONECTOR


if __name__ == "__main__":
    test_factory_simulado_devuelve_none()
    test_factory_tipo_desconocido_devuelve_none()
    test_factory_ib_construye_conector_sin_conectar()
    test_ib_connector_cumple_protocolo()
    test_tipos_con_conector_incluye_ib()
    print("OK")
