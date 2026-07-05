"""Tests del catch-up de jobs diarios (background_engine).

Los jobs cron de series diarias (lesson_diaria, sentiment_diario) pierden el
día entero si el motor no estaba vivo a su hora. _catch_up_diario los dispara
al arranque cuando falta la fila del día en la DB.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.background_engine import _catch_up_diario, _hay_registro_dia


def test_no_dispara_si_ya_corrio():
    assert _catch_up_diario(0, 0, ya_corrio=True) == {}


def test_dispara_si_hora_pasada_y_no_corrio():
    # hora 00:00 ya pasó siempre (o es exactamente ahora)
    kwargs = _catch_up_diario(0, 0, ya_corrio=False)
    assert "next_run_time" in kwargs
    assert kwargs["next_run_time"] > datetime.now(UTC)


def test_no_dispara_si_hora_futura():
    now = datetime.now(UTC)
    # una hora que aún no llega hoy (salvo el borde exacto de las 23:59)
    if now.hour == 23 and now.minute >= 59:
        return
    assert _catch_up_diario(23, 59, ya_corrio=False) == {}


def test_hay_registro_dia_fecha_inexistente():
    # market_sentiment existe pero seguro no tiene filas de 1999
    assert _hay_registro_dia("market_sentiment", "timestamp", "1999-01-01") is False


def test_hay_registro_dia_error_devuelve_true():
    # tabla inexistente → error → True (no disparar un job de más)
    assert _hay_registro_dia("tabla_que_no_existe", "x", "2026-01-01") is True
