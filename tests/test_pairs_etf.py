"""Pruebas del experimento pairs Fase D (training/pairs_etf_faseD.py) con pares
sintéticos: un spread OU (reversión real) debe pasar la selección y dar trades
rentables al hacer fade; una caminata aleatoria debe ser rechazada.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.pairs_etf_faseD import (  # noqa: E402
    H_MAX,
    Z_IN,
    half_life,
    seleccionar,
    signals,
    simular_par,
)


def _par_ou(hl=15.0, n=2000, sd_ruido=0.01, seed=3):
    """la = lb + spread OU con half-life conocida (β=1)."""
    rng = np.random.default_rng(seed)
    lb = np.cumsum(rng.normal(0, 0.01, n)) + 4.0  # caminata (precio log del leg B)
    lam = 2 ** (-1.0 / hl) - 1.0
    sp = np.zeros(n)
    for t in range(1, n):
        sp[t] = sp[t - 1] * (1 + lam) + rng.normal(0, sd_ruido)
    return lb + sp, lb


def test_half_life_detecta_reversion():
    la, lb = _par_ou(hl=15.0)
    lam, hl = half_life(la - lb)  # β verdadera = 1
    assert lam < 0
    assert 8 <= hl <= 30  # estimación razonable de la HL=15 plantada


def test_seleccion_pasa_ou_y_rechaza_random_walk():
    la, lb = _par_ou(hl=15.0)
    assert seleccionar(la, lb)["pasa"] is True
    rng = np.random.default_rng(9)
    la_rw = lb_rw = None
    lb_rw = np.cumsum(rng.normal(0, 0.01, 2000)) + 4.0
    la_rw = np.cumsum(rng.normal(0, 0.01, 2000)) + 4.0  # spread = caminata (no revierte)
    assert seleccionar(la_rw, lb_rw)["pasa"] is False


def test_simular_par_respeta_regla_y_gana_en_ou():
    la, lb = _par_ou(hl=10.0, n=1500, sd_ruido=0.008, seed=5)
    fechas = pd.date_range("2018-01-01", periods=len(la), freq="B").to_numpy()
    z, beta = signals(la, lb)
    trades = simular_par(la, lb, fechas, z, beta)
    assert len(trades) >= 10
    assert all(t["dias"] <= H_MAX for t in trades)
    # todas las entradas ocurrieron con |z| > Z_IN (por construcción del bucle)
    assert all(abs(z[np.where(fechas == np.datetime64(t["fecha"]))[0][0]]) > Z_IN for t in trades)
    # en un spread OU limpio, el fade debe ser rentable neto en promedio
    assert np.mean([t["ret"] for t in trades]) > 0
