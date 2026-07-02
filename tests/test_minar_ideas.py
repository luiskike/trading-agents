"""Pruebas del puente descubridor → harness (training/minar_ideas.py).
Datasets sintéticos (sin DB): un patrón plantado con edge real debe salir del
árbol Y pasar las compuertas sobre el OOS; el ruido no debe producir un 3/3.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.minar_ideas import (  # noqa: E402
    _gate_walkforward_pts,
    render,
    validar_reglas,
)

UMBRAL_WIN = 5.0  # espejo de descubridor_patrones.UMBRAL_WIN_PTS


def _df(regimenes, rets):
    """Dataset sintético con el esquema de _cargar_dataset del descubridor."""
    n = len(rets)
    return pd.DataFrame(
        {
            "candidato": ["BUY"] * n,
            "bloqueado_por": ["ninguno"] * n,
            "confianza": [0.4] * n,
            "umbral": [0.5] * n,
            "consenso": [1] * n,
            "regimen": regimenes,
            "momento_sesion": ["media"] * n,
            "tendencia_1m": ["NEUTRAL"] * n,
            "tendencia_15m": ["NEUTRAL"] * n,
            "tendencia_1h": ["NEUTRAL"] * n,
            "tendencia_fuerza": [0.3] * n,
            "volumen_relativo": [1.0] * n,
            "presion_bajista": [0] * n,
            "f1": [0.1] * n,
            "f2": [0.1] * n,
            "f3": [0.0] * n,
            "f4": [0.1] * n,
            "f5": [0.0] * n,
            "hora_utc": [15] * n,
            "ret_30m": rets,
            "win": [int(r > UMBRAL_WIN) for r in rets],
        }
    )


def _dataset_con_edge(n=1500, seed=11):
    """40% señales en TENDENCIA con media +12 pts (edge real); resto en
    RANGO con media -8 (anti-patrón real). Mezclado de forma reproducible."""
    rng = np.random.default_rng(seed)
    regs, rets = [], []
    for _ in range(n):
        if rng.random() < 0.4:
            regs.append("TENDENCIA")
            rets.append(float(rng.normal(12, 4)))
        else:
            regs.append("RANGO")
            rets.append(float(rng.normal(-8, 4)))
    return _df(regs, rets)


def test_patron_plantado_pasa_el_harness():
    res = validar_reglas(df=_dataset_con_edge(), B=400, seed=3)
    assert res.estado == "ok"
    assert res.k_reglas >= 1
    assert res.alpha_corregido is not None and res.alpha_corregido <= 0.05
    con_poder = [r for r in res.reglas if r.poder_ok]
    assert con_poder, "el patrón plantado debe tener muestra OOS"
    assert any(r.votos == 3 for r in con_poder), "un edge de +12 pts debe salir 3/3"
    assert any("regimen" in r.descripcion() for r in con_poder)
    assert isinstance(render(res), str)


def test_antipatron_plantado_valida_en_espejo():
    res = validar_reglas(df=_dataset_con_edge(), B=400, seed=3)
    antis = [r for r in res.reglas if r.tipo == "ANTI-REGLA" and r.poder_ok]
    assert antis, "el RANGO perdedor debe salir como anti-regla"
    # en espejo: media neta POSITIVA significa que evitarla suma
    assert any(r.votos >= 2 and r.media_neta > 0 for r in antis)


def test_ruido_no_produce_tres_de_tres():
    rng = np.random.default_rng(5)
    regs = [("TENDENCIA" if rng.random() < 0.5 else "RANGO") for _ in range(1500)]
    rets = [float(rng.normal(0, 8)) for _ in range(1500)]
    res = validar_reglas(df=_df(regs, rets), B=400, seed=5)
    assert not any(r.votos == 3 for r in res.reglas), "ruido puro no debe pasar el harness"


def test_pocos_datos_insuficiente():
    res = validar_reglas(df=_dataset_con_edge(n=120), B=100, seed=1)
    assert res.estado == "insuficiente"
    assert res.reglas == []


def test_gate_walkforward_pts():
    ok = _gate_walkforward_pts(np.array([3.0] * 40))
    assert ok["ambos_positivos"] is True
    mal = _gate_walkforward_pts(np.array([5.0] * 20 + [-5.0] * 20))
    assert mal["ambos_positivos"] is False
