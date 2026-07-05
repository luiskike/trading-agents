"""Pruebas de la descomposición overnight/intradía (training/analisis_overnight.py)."""

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from training.analisis_overnight import descomponer_sesiones  # noqa: E402


def _dos_dias(open2=110.0):
    """Dos sesiones RTH planas (día 1 en 100, día 2 en open2): toda la variación
    queda en el hueco overnight."""
    frames = []
    for fecha, precio in [("2025-03-10", 100.0), ("2025-03-11", open2)]:
        idx = pd.date_range(f"{fecha} 09:30", periods=390, freq="1min", tz="America/New_York")
        frames.append(
            pd.DataFrame(
                {"open": precio, "high": precio, "low": precio, "close": precio, "volume": 1.0},
                index=idx,
            )
        )
    return pd.concat(frames)


def test_deriva_en_el_hueco_overnight():
    ses = descomponer_sesiones(_dos_dias(open2=110.0))
    assert len(ses) == 2
    assert ses[0]["overnight_log"] is None  # primera sesión sin previo
    assert ses[0]["intradia_log"] == pytest.approx(0.0)
    assert ses[1]["overnight_log"] == pytest.approx(math.log(110 / 100))
    assert ses[1]["overnight_pts"] == pytest.approx(10.0)
    assert ses[1]["intradia_log"] == pytest.approx(0.0)


def test_hueco_largo_excluye_overnight():
    df = _dos_dias()
    # separar la segunda sesión 10 días: el overnight no debe computarse
    df2 = df.copy()
    idx = df2.index.to_series()
    mask = idx.dt.date == pd.Timestamp("2025-03-11").date()
    df2.index = pd.DatetimeIndex(list(idx[~mask]) + list(idx[mask] + pd.Timedelta(days=10)))
    ses = descomponer_sesiones(df2)
    assert len(ses) == 2
    assert ses[1]["overnight_log"] is None


def test_dia_corto_descartado():
    df = _dos_dias().iloc[: 390 + 100]  # segunda sesión con solo 100 velas
    ses = descomponer_sesiones(df)
    assert len(ses) == 1
