"""Pruebas del generador momentum intradía (Gao et al.) — días sintéticos 1m."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.backtest_intraday_momentum import (  # noqa: E402
    COSTO_PTS,
    gate_permutacion_signos,
    simular_dia_momentum,
)


def _dia(closes):
    idx = pd.date_range("2025-03-10 09:30", periods=len(closes), freq="1min", tz="America/New_York")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1.0},
        index=idx,
    )


def test_senal_alcista_sigue_larga_y_gana():
    # 1ª media hora sube (100→130); última media hora sigue subiendo (150→180)
    closes = [100.0 + i for i in range(30)]  # 09:30-09:59: 100..129
    closes += [140.0] * 330  # tramo medio plano
    closes += [150.0 + i for i in range(30)]  # 15:30-15:59: 150..179
    t = simular_dia_momentum(_dia(closes))
    assert t is not None and t["side"] == "BUY"
    assert t["magnitud"] == pytest.approx(29.0)
    # entrada 15:30 (150) → salida 15:55 (175): +25 pts
    assert t["pnl_pts"] == pytest.approx(25.0)
    assert t["ganadora"] is True


def test_senal_bajista_sigue_corta():
    closes = [100.0 - i for i in range(30)]  # baja 100→71
    closes += [80.0] * 330
    closes += [80.0 - i for i in range(30)]  # sigue bajando
    t = simular_dia_momentum(_dia(closes))
    assert t is not None and t["side"] == "SELL"
    assert t["pnl_pts"] > 0


def test_dia_plano_sin_senal():
    assert simular_dia_momentum(_dia([100.0] * 390)) is None


def test_dia_incompleto_descartado():
    assert simular_dia_momentum(_dia([100.0 + i for i in range(60)])) is None


def test_permutacion_signos_detecta_senal_real():
    rng = np.random.default_rng(0)
    # señal real: la dirección acierta el 65% de días con movimiento de 10 pts
    moves = list(rng.normal(0, 10, 400))
    obs = float(np.mean([abs(m) if rng.random() < 0.65 else -abs(m) for m in moves])) - COSTO_PTS
    g = gate_permutacion_signos(moves, obs, B=800, rng=rng)
    assert g["significativo"] is True
    # sin señal (media ~0 neta) no debe ser significativo
    g2 = gate_permutacion_signos(moves, 0.0 - COSTO_PTS, B=800, rng=rng)
    assert g2["significativo"] is False
