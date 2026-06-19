"""Test del rollover de _seleccionar_front_month: debe excluir contratos vencidos.

IB sigue listando el contrato expirado el día después de su last-trade; el bug
era tomar el primero a ciegas y elegir el muerto. La selección es lógica pura
(sin IB), así que se prueba directamente.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ib_connector import IBConnector


def _detalle(local_symbol: str, last_trade: str):
    contrato = SimpleNamespace(
        localSymbol=local_symbol,
        lastTradeDateOrContractMonth=last_trade,
    )
    return SimpleNamespace(contract=contrato)


def _hoy():
    return datetime.now(UTC).strftime("%Y%m%d")


def test_front_month_excluye_vencido():
    ayer = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y%m%d")
    proximo = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y%m%d")
    # orden de IB: el vencido primero (como pasó con MNQM6 el 2026-06-19)
    detalles = [_detalle("MNQM6", ayer), _detalle("MNQU6", proximo)]
    c = IBConnector._seleccionar_front_month(detalles, "MNQ")
    assert c.localSymbol == "MNQU6", "debe rollar al vigente, no al vencido"


def test_front_month_mantiene_contrato_de_hoy():
    # un contrato cuyo last-trade es exactamente hoy sigue siendo vigente
    proximo = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y%m%d")
    detalles = [_detalle("MNQM6", _hoy()), _detalle("MNQU6", proximo)]
    c = IBConnector._seleccionar_front_month(detalles, "MNQ")
    assert c.localSymbol == "MNQM6"


def test_front_month_elige_el_mas_proximo_vigente():
    d1 = (datetime.now(UTC) + timedelta(days=30)).strftime("%Y%m%d")
    d2 = (datetime.now(UTC) + timedelta(days=120)).strftime("%Y%m%d")
    # desordenados a propósito: debe ordenar y elegir el más próximo vigente
    detalles = [_detalle("MNQZ6", d2), _detalle("MNQU6", d1)]
    c = IBConnector._seleccionar_front_month(detalles, "MNQ")
    assert c.localSymbol == "MNQU6"


def test_front_month_todos_vencidos_cae_al_mas_proximo():
    a1 = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y%m%d")
    a2 = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y%m%d")
    detalles = [_detalle("MNQH6", a1), _detalle("MNQM6", a2)]
    c = IBConnector._seleccionar_front_month(detalles, "MNQ")
    # sin vigentes, fallback al más próximo (el menos vencido tras ordenar = primero)
    assert c.localSymbol == "MNQH6"


if __name__ == "__main__":
    test_front_month_excluye_vencido()
    test_front_month_mantiene_contrato_de_hoy()
    test_front_month_elige_el_mas_proximo_vigente()
    test_front_month_todos_vencidos_cae_al_mas_proximo()
    print("OK")
