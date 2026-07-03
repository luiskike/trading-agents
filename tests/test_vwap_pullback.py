"""Pruebas del generador "retroceso a VWAP" (Fase C, segundo setup del harness).
Usa días sintéticos de 1m (sin CSV) para verificar la lógica pura de simular_dia_vwap:
detección de extensión, entrada al toque del VWAP, stop fijo y salida EOD.
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.backtest_vwap_pullback import (  # noqa: E402
    EXT_MIN,
    STOP_PTS,
    simular_dia_vwap,
)


def _dia(closes, lows=None, highs=None, vol=1.0):
    """Construye un día RTH sintético de 1m (09:30 ET en adelante) desde una lista
    de cierres; low/high = close salvo override puntual {idx: valor}."""
    n = len(closes)
    idx = pd.date_range("2025-03-10 09:30", periods=n, freq="1min", tz="America/New_York")
    lows_l = list(closes)
    highs_l = list(closes)
    for i, v in (lows or {}).items():
        lows_l[i] = v
    for i, v in (highs or {}).items():
        highs_l[i] = v
    return pd.DataFrame(
        {
            "open": closes,
            "high": highs_l,
            "low": lows_l,
            "close": closes,
            "volume": [vol] * n,
        },
        index=idx,
    )


def _dia_pullback_buy(final=200.0):
    """Plano en 100 (VWAP~100), sube a 160 (extensión BUY), a las ~11:30 una vela
    toca el VWAP (low=90) con cierre 120, luego va a `final` hasta el cierre."""
    closes = [100.0] * 30  # 09:30-10:00
    closes += [160.0] * 90  # 10:00-11:30 extendido sobre el VWAP
    closes += [120.0]  # 11:30 vela de retroceso (low tocará el VWAP)
    closes += [final] * (390 - len(closes) - 1) + [final]
    return _dia(closes, lows={120: 90.0})


def test_pullback_buy_gana_hasta_cierre():
    t = simular_dia_vwap(_dia_pullback_buy(final=200.0))
    assert t is not None
    assert t["side"] == "BUY"
    assert t["magnitud"] >= EXT_MIN
    # entrada al cierre de la vela del toque (120) y salida EOD (200)
    assert t["pnl_pts"] == 80.0
    assert t["ganadora"] is True


def test_pullback_buy_salta_el_stop():
    # tras el toque el precio se derrumba: la pérdida queda acotada por el stop fijo
    t = simular_dia_vwap(_dia_pullback_buy(final=20.0))
    assert t is not None
    assert t["side"] == "BUY"
    assert t["pnl_pts"] == -STOP_PTS  # no la caída completa (120 → 20)


def test_sin_extension_no_hay_candidato():
    # día plano: nunca se extiende EXT_MIN pts del VWAP
    t = simular_dia_vwap(_dia([100.0] * 390))
    assert t is None


def test_extension_sin_retroceso_no_entra():
    # se extiende pero nunca vuelve a tocar el VWAP
    closes = [100.0] * 30 + [160.0] * 360
    t = simular_dia_vwap(_dia(closes))
    assert t is None


def test_extension_bajista_da_sell():
    closes = [100.0] * 30  # VWAP ~100
    closes += [40.0] * 90  # extendido POR DEBAJO → lado SELL
    closes += [80.0]  # retroceso: high tocará el VWAP
    closes += [10.0] * (390 - len(closes))  # sigue cayendo → SELL gana
    t = simular_dia_vwap(_dia(closes, highs={120: 110.0}))
    assert t is not None
    assert t["side"] == "SELL"
    assert t["ganadora"] is True


def test_sin_volumen_no_hay_vwap():
    t = simular_dia_vwap(_dia_pullback_buy().assign(volume=0.0))
    assert t is None


def test_dia_corto_descartado():
    t = simular_dia_vwap(_dia([100.0] * 100))
    assert t is None


def test_cruces_vwap_dia_limpio_es_cero():
    # día de un solo lado: tras la extensión el cierre nunca vuelve bajo el VWAP
    t = simular_dia_vwap(_dia_pullback_buy(final=200.0))
    assert t is not None
    assert t["cruces_vwap"] == 0


def test_cruces_vwap_cuenta_el_serrucho():
    # extensión a las 10:00 y luego serrucho cruzando el VWAP ANTES de la ventana
    # de entrada (10:01-10:19); la entrada llega a las 11:30 → los cruces cuentan
    closes = [100.0] * 30  # 09:30-09:59 plano (VWAP ~100)
    closes += [160.0]  # 10:00 extensión BUY (+60 sobre VWAP)
    for i in range(19):  # 10:01-10:19 alterna 40/160 → cruza el VWAP cada vela
        closes += [40.0 if i % 2 == 0 else 160.0]
    closes += [160.0] * 70  # 10:20-11:29 sostenido arriba
    closes += [120.0]  # 11:30 vela de retroceso (low toca el VWAP)
    closes += [200.0] * (390 - len(closes))
    t = simular_dia_vwap(_dia(closes, lows={120: 90.0}))
    assert t is not None and t["side"] == "BUY"
    assert t["cruces_vwap"] >= 10  # el serrucho quedó contado

    # y el filtro de régimen tendencial lo excluye
    from training.validar_idea import IdeaSpec, aplicar_filtro

    assert aplicar_filtro([t], IdeaSpec("x", cruces_max=2, setup="vwap")) == []
    limpio = simular_dia_vwap(_dia_pullback_buy(final=200.0))
    assert len(aplicar_filtro([limpio], IdeaSpec("x", cruces_max=2, setup="vwap"))) == 1
