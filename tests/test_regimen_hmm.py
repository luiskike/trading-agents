"""Pruebas del HMM de regímenes (training/regimen_hmm.py) con datos sintéticos."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.regimen_hmm import entrenar_hmm, estados_causales  # noqa: E402


def _serie_dos_regimenes(seed=1):
    """400 días tranquilos (σ=0.5%) + 200 violentos (σ=3%) + 400 tranquilos."""
    rng = np.random.default_rng(seed)
    r = np.concatenate(
        [
            rng.normal(0, 0.005, 400),
            rng.normal(0, 0.03, 200),
            rng.normal(0, 0.005, 400),
        ]
    )
    verdad = np.array([0] * 400 + [1] * 200 + [0] * 400)
    return r, verdad


def test_baum_welch_recupera_los_dos_sigmas():
    r, _ = _serie_dos_regimenes()
    p = entrenar_hmm(r)
    sd = np.sort(p["sd"])
    assert sd[1] / sd[0] > 3  # regímenes claramente separados
    assert 0.003 < sd[0] < 0.010
    assert 0.02 < sd[1] < 0.045


def test_estados_causales_aciertan_los_bloques():
    r, verdad = _serie_dos_regimenes()
    p = entrenar_hmm(r)
    low = int(np.argmin(p["sd"]))
    pred = estados_causales(r, p)
    pred_bin = (pred != low).astype(int)  # 1 = alta vol
    acierto = float(np.mean(pred_bin == verdad))
    assert acierto > 0.85  # tolera el rezago causal en los bordes de bloque


def test_clasificacion_no_usa_el_retorno_del_propio_dia():
    r, _ = _serie_dos_regimenes()
    p = entrenar_hmm(r)
    r2 = r.copy()
    r2[-1] = 0.25  # shock brutal en el ÚLTIMO día
    pred1 = estados_causales(r, p)
    pred2 = estados_causales(r2, p)
    # cambiar r_t no puede cambiar la clasificación de t (solo la de t+1 en adelante,
    # y aquí no hay t+1): las dos series deben clasificar IGUAL todos los días
    assert np.array_equal(pred1, pred2)
