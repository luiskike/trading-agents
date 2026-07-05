"""Tests del empujón diario de práctica deliberada (core/nudge_practica.py)."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.nudge_practica import mensaje_nudge

_LUNES = datetime(2026, 6, 29, 13, 25, tzinfo=UTC)
_SABADO = datetime(2026, 7, 4, 13, 25, tzinfo=UTC)


def test_finde_no_manda():
    stats = {"hoy": 0, "semana": 0, "dias_sin": None, "ultima": None}
    assert mensaje_nudge(stats, _SABADO) is None


def test_ya_practico_hoy_no_manda():
    stats = {"hoy": 2, "semana": 5, "dias_sin": 0, "ultima": "2026-06-29T12:00:00"}
    assert mensaje_nudge(stats, _LUNES) is None


def test_nunca_practico_mensaje_primera_vez():
    stats = {"hoy": 0, "semana": 0, "dias_sin": None, "ultima": None}
    msg = mensaje_nudge(stats, _LUNES)
    assert msg is not None
    assert "ninguna decisión" in msg


def test_racha_rota_menciona_dias():
    stats = {"hoy": 0, "semana": 1, "dias_sin": 4, "ultima": "2026-06-25T14:00:00"}
    msg = mensaje_nudge(stats, _LUNES)
    assert msg is not None
    assert "4 días" in msg


def test_activo_recuerda_conteo_semanal():
    stats = {"hoy": 0, "semana": 3, "dias_sin": 1, "ultima": "2026-06-28T14:00:00"}
    msg = mensaje_nudge(stats, _LUNES)
    assert msg is not None
    assert "3 decisiones" in msg
