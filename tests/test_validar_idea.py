"""Pruebas de Fase C — 'Valida mi idea'. Usa trades sintéticos (sin CSV ni DB) para
verificar el filtro y las tres compuertas: una idea con edge real pasa, una nula no,
y la compuerta de poder corta cuando hay poca muestra.
"""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.validar_idea import (  # noqa: E402
    N_MIN,
    IdeaSpec,
    aplicar_filtro,
    gate_bootstrap,
    gate_permutacion,
    gate_walkforward,
    parsear_idea,
    render,
    validar,
)


def _trade(fecha, weekday, side="BUY", aligned=True, orb_range=80.0, pnl_pts=1.0):
    return {
        "fecha": fecha,
        "weekday": weekday,
        "side": side,
        "dir_up": True,
        "aligned": aligned,
        "orb_range": orb_range,
        "pnl_pts": pnl_pts,
        "pnl_usd": round(pnl_pts * 2.0, 2),  # MNQ $2/pt
        "ganadora": pnl_pts > 0,
    }


def _mezcla(n_jue_buenos, n_ruido, rng):
    """n_jue_buenos jueves claramente positivos + n_ruido trades de media ~0 (otros días)."""
    trades = []
    for i in range(n_jue_buenos):
        # jueves: media netamente > costo (pnl_usd ~ +30, neto ~ +27)
        trades.append(_trade(f"20{19 + i % 7}-03-15", weekday=3, pnl_pts=float(rng.normal(15, 4))))
    for i in range(n_ruido):
        wd = int(rng.integers(0, 3))  # lun-mié
        trades.append(_trade(f"20{19 + i % 7}-06-10", weekday=wd, pnl_pts=float(rng.normal(0, 8))))
    return trades


# ── Filtro ────────────────────────────────────────────────────────────────────
def test_aplicar_filtro_dias_lado_alineado():
    trades = [
        _trade("2020-01-02", 3, side="BUY", aligned=True, orb_range=90),
        _trade("2020-01-03", 4, side="SELL", aligned=False, orb_range=40),
        _trade("2020-01-06", 0, side="BUY", aligned=True, orb_range=120),
    ]
    spec = IdeaSpec("x", dias=(3,), lado="BUY", alineado=True, rango_min=60)
    sub = aplicar_filtro(trades, spec)
    assert len(sub) == 1 and sub[0]["fecha"] == "2020-01-02"


def test_parsear_idea_dias_y_lado():
    spec = parsear_idea("mi idea", lado="buy", dias="jue,vie", alineado=True, rango_min=50)
    assert spec.lado == "BUY"
    assert spec.dias == (3, 4)
    assert spec.alineado is True
    assert spec.rango_min == 50


def test_parsear_idea_dia_invalido():
    with pytest.raises(ValueError):
        parsear_idea("x", dias="lunes")


def test_parsear_idea_setup_vwap_e_invalido():
    spec = parsear_idea("retroceso vwap", setup="vwap", rango_min=50)
    assert spec.setup == "vwap"
    assert "extensión previa a VWAP" in spec.descripcion()
    with pytest.raises(ValueError):
        parsear_idea("x", setup="fibonacci")


def test_aplicar_filtro_vol_rel():
    # días sin dato de participación (vol_rel None) quedan fuera del filtro
    trades = [
        {**_trade("2020-01-02", 3), "vol_rel": 2.1},
        {**_trade("2020-01-03", 4), "vol_rel": 0.8},
        {**_trade("2020-01-06", 0), "vol_rel": None},
    ]
    sub = aplicar_filtro(trades, IdeaSpec("x", vol_rel_min=1.5))
    assert len(sub) == 1 and sub[0]["vol_rel"] == 2.1
    assert "vol. relativo" in IdeaSpec("x", vol_rel_min=1.5).descripcion()


def test_vol_primera_hora_y_simular_dia_con_vol_rel():
    import pandas as pd

    from training.backtest_orb_filtros import _vol_primera_hora, simular_dia

    idx = pd.date_range("2025-03-10 09:30", periods=390, freq="1min", tz="America/New_York")
    n = len(idx)
    # rango ORB (09:30-11:00 incl.) plano en 100 con un low artificial en 40
    # (rango 60 pts >= 50) y ruptura alcista DESPUÉS de las 11:00
    closes = [100.0] * 91 + [200.0] * (n - 91)
    df = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 10.0},
        index=idx,
    )
    df.iloc[0, df.columns.get_loc("low")] = 40.0
    assert _vol_primera_hora(df) == pytest.approx(60 * 10.0)
    t = simular_dia(df, vol_rel=1.73)
    assert t is not None and t["vol_rel"] == 1.73
    t2 = simular_dia(df)  # sin dato → None, sin romper
    assert t2 is not None and t2["vol_rel"] is None


def test_aplicar_filtro_magnitud_generica():
    # candidatos estilo vwap: llevan `magnitud` en vez de `orb_range`
    trades = [
        {**_trade("2020-01-02", 3), "magnitud": 80.0},
        {**_trade("2020-01-03", 4), "magnitud": 35.0},
    ]
    for t in trades:
        t.pop("orb_range")
    spec = IdeaSpec("x", rango_min=50, setup="vwap")
    sub = aplicar_filtro(trades, spec)
    assert len(sub) == 1 and sub[0]["magnitud"] == 80.0


# ── Compuertas individuales ─────────────────────────────────────────────────────
def test_gate_bootstrap_excluye_0_con_serie_positiva():
    rng = np.random.default_rng(0)
    netos = list(rng.normal(25, 5, 200))
    g = gate_bootstrap(netos, B=500, rng=rng)
    assert g["excluye_0"] is True
    assert g["media"] > 0


def test_gate_bootstrap_incluye_0_con_media_nula():
    rng = np.random.default_rng(0)
    netos = list(rng.normal(0, 20, 200))
    g = gate_bootstrap(netos, B=500, rng=rng)
    assert g["excluye_0"] is False


def test_gate_permutacion_detecta_subconjunto_especial():
    rng = np.random.default_rng(1)
    # 60 buenos (media alta) + 300 ruido; el subconjunto bueno debe ser improbable por azar
    buenos = list(rng.normal(30, 5, 60))
    ruido = list(rng.normal(0, 10, 300))
    todos = buenos + ruido
    obs = float(np.mean(buenos))
    g = gate_permutacion(todos, k=len(buenos), obs_mean=obs, B=1000, rng=rng)
    assert g["significativo"] is True


def test_gate_walkforward_requiere_ambos_periodos():
    # train positivo, test negativo -> no pasa
    train = [_trade(f"2021-03-1{i % 9}", 3, pnl_pts=10) for i in range(20)]
    test = [_trade(f"2025-03-1{i % 9}", 3, pnl_pts=-10) for i in range(20)]
    g = gate_walkforward(train + test)
    assert g["ambos_pf_mayor_1"] is False


# ── Veredicto end-to-end ────────────────────────────────────────────────────────
def test_validar_idea_con_edge_real_pasa():
    rng = np.random.default_rng(7)
    trades = _mezcla(n_jue_buenos=120, n_ruido=300, rng=rng)
    spec = IdeaSpec("ruptura jueves", dias=(3,))
    res = validar(spec, trades=trades, B=800, seed=7)
    assert res.poder_ok is True
    assert res.votos >= 2
    assert "SÍ" in res.veredicto or "PROMETEDOR" in res.veredicto
    assert isinstance(render(res), str)


def test_validar_idea_nula_no_pasa():
    rng = np.random.default_rng(3)
    # todo ruido media ~0; filtrar por un día no añade edge
    trades = [
        _trade(f"20{19 + i % 7}-06-10", int(rng.integers(0, 5)), pnl_pts=float(rng.normal(0, 8)))
        for i in range(500)
    ]
    spec = IdeaSpec("corazonada lunes", dias=(0,))
    res = validar(spec, trades=trades, B=800, seed=3)
    assert res.poder_ok is True
    assert res.votos <= 1
    assert "NO" in res.veredicto


def test_validar_idea_muestra_insuficiente():
    trades = [_trade("2021-03-15", 3, pnl_pts=10) for _ in range(N_MIN - 5)]
    spec = IdeaSpec("muy pocos", dias=(3,))
    res = validar(spec, trades=trades, B=200, seed=1)
    assert res.poder_ok is False
    assert "INSUFICIENTE" in res.veredicto
    assert res.bootstrap is None
