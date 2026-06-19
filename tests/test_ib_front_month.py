"""Test del rollover de _front_month: debe excluir contratos vencidos.

IB sigue listando el contrato expirado el día después de su last-trade; el bug
era tomar detalles[0] a ciegas y elegir el muerto. Se mockea reqContractDetails
para no depender de IB Gateway.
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


class _FakeIB:
    def __init__(self, detalles):
        self._detalles = detalles

    def reqContractDetails(self, _gen):
        return list(self._detalles)


def _hoy():
    return datetime.now(UTC).strftime("%Y%m%d")


def test_front_month_excluye_vencido():
    ayer = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y%m%d")
    proximo = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y%m%d")
    conn = IBConnector()
    # orden de IB: el vencido primero (como pasó con MNQM6 el 2026-06-19)
    conn._ib = _FakeIB([_detalle("MNQM6", ayer), _detalle("MNQU6", proximo)])
    contrato = conn._front_month("MNQ")
    assert contrato.localSymbol == "MNQU6", "debe rollar al vigente, no al vencido"


def test_front_month_mantiene_contrato_de_hoy():
    # un contrato cuyo last-trade es exactamente hoy sigue siendo vigente
    proximo = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y%m%d")
    conn = IBConnector()
    conn._ib = _FakeIB([_detalle("MNQM6", _hoy()), _detalle("MNQU6", proximo)])
    contrato = conn._front_month("MNQ")
    assert contrato.localSymbol == "MNQM6"


def test_front_month_cachea():
    proximo = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y%m%d")
    conn = IBConnector()
    conn._ib = _FakeIB([_detalle("MNQU6", proximo)])
    primero = conn._front_month("MNQ")
    # si se vacía la lista de IB, el segundo llamado debe venir de caché
    conn._ib = _FakeIB([])
    segundo = conn._front_month("MNQ")
    assert primero is segundo


if __name__ == "__main__":
    test_front_month_excluye_vencido()
    test_front_month_mantiene_contrato_de_hoy()
    test_front_month_cachea()
    print("OK")
