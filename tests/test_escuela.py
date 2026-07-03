"""Pruebas de la Escuela del Profesor (core/escuela.py): progresión gateada,
tareas verificadas contra el diario del alumno, e idempotencia. DB temporal.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import data.db as db_mod  # noqa: E402
from core import escuela  # noqa: E402


@pytest.fixture()
def db_tmp(tmp_path, monkeypatch):
    """DB temporal + espejo del vault desviado (no toca datos reales)."""
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(escuela, "VAULT_ESCUELA", tmp_path / "escuela.md")
    return tmp_path


def _crear_diario(con_filas=0, con_stop_obj=False, con_resultado=False, por_dia=1):
    """Diario mínimo; reparte las filas en fechas distintas (por_dia por fecha)."""
    with db_mod.connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS decisiones_profesor ("
            "id INTEGER PRIMARY KEY, ts_utc TEXT, autor TEXT DEFAULT 'humano', "
            "invalidacion REAL, objetivo REAL, resultado TEXT)"
        )
        for i in range(con_filas):
            conn.execute(
                "INSERT INTO decisiones_profesor (ts_utc, autor, invalidacion, objetivo, "
                "resultado) VALUES (?, 'humano', ?, ?, ?)",
                (
                    f"2026-07-{i // por_dia % 28 + 1:02d}T14:00:00+00:00",
                    29350.0 if con_stop_obj else None,
                    29500.0 if con_stop_obj else None,
                    "gano" if con_resultado else None,
                ),
            )
        conn.commit()


def test_arranca_en_la_primera_leccion(db_tmp):
    lec = escuela.leccion_actual()
    assert lec is not None and lec.id == escuela.LECCIONES[0].id
    assert "ESCUELA" in escuela.render_leccion(lec)


def test_teoricas_avanzan_y_son_idempotentes(db_tmp):
    ok, msg = escuela.completar()
    assert ok and escuela.LECCIONES[0].id in msg
    assert escuela.leccion_actual().id == escuela.LECCIONES[1].id
    # completar la misma otra vez no duplica
    ok2, msg2 = escuela.completar(escuela.LECCIONES[0].id)
    assert ok2 is False and "ya estaba" in msg2


def test_tarea_bloquea_sin_datos_y_pasa_con_datos(db_tmp):
    # avanzar todas las teóricas hasta la primera con tarea (3.1)
    while (lec := escuela.leccion_actual()) is not None and lec.verificacion is None:
        assert escuela.completar()[0]
    assert lec is not None and lec.verificacion == "decision_registrada"

    ok, msg = escuela.completar()
    assert ok is False and "Tarea pendiente" in msg

    _crear_diario(con_filas=1)
    ok, msg = escuela.completar()
    assert ok is True
    assert escuela.leccion_actual().id != lec.id


def test_verificaciones_distinguen_decision_completa(db_tmp):
    _crear_diario(con_filas=2, con_stop_obj=False)
    ok, _ = escuela.VERIFICACIONES["decision_completa"]()
    assert ok is False
    _crear_diario(con_filas=1, con_stop_obj=True)
    ok, _ = escuela.VERIFICACIONES["decision_completa"]()
    assert ok is True


def test_progreso_lista_todos_los_modulos(db_tmp):
    txt = escuela.render_progreso()
    for lec in escuela.LECCIONES:
        assert lec.id in txt
    assert "M0" in txt and "M4" in txt


def _crear_trades(pnls_regimen):
    """Tabla trades mínima con contexto_mercado JSON (como la real)."""
    import json

    with db_mod.connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY, "
            "pnl REAL, contexto_mercado TEXT, fecha_cierre TEXT)"
        )
        for i, (pnl, reg) in enumerate(pnls_regimen):
            conn.execute(
                "INSERT INTO trades (pnl, contexto_mercado, fecha_cierre) VALUES (?, ?, ?)",
                (pnl, json.dumps({"regimen": reg}), f"2026-07-{i % 28 + 1:02d}"),
            )
        conn.commit()


def test_conocimiento_vivo_en_leccion_regimen(db_tmp):
    # sin datos: la lección se renderiza limpia, sin anexo
    lec = escuela._POR_ID["2.2-regimen"]
    assert "CONOCIMIENTO VIVO" not in escuela.render_leccion(lec)
    # con trades reales del motor: el anexo aparece con stats por régimen
    _crear_trades([(100.0, "RANGO_LATERAL")] * 8 + [(-50.0, "TENDENCIA_ALCISTA_FUERTE")] * 8)
    txt = escuela.render_leccion(lec)
    assert "CONOCIMIENTO VIVO" in txt
    assert "RANGO_LATERAL" in txt and "TENDENCIA_ALCISTA_FUERTE" in txt


def test_anexo_riesgo_calcula_racha(db_tmp):
    _crear_trades([(10.0, "X")] * 5 + [(-20.0, "X")] * 4 + [(15.0, "X")] * 5)
    anexo = escuela._anexo_riesgo()
    assert anexo is not None and "4 pérdidas" in anexo


def test_novedades_y_sesion_no_revientan_sin_datos(db_tmp):
    txt = escuela.novedades()
    assert "MIENTRAS NO ESTABAS" in txt
    ses = escuela.sesion_estudio()
    assert "MIENTRAS NO ESTABAS" in ses and "ESCUELA DEL PROFESOR" in ses


def test_disciplina_fondeada_exige_las_tres_condiciones(db_tmp):
    # 12 revisadas con stop, 1 por día → pasa
    _crear_diario(con_filas=12, con_stop_obj=True, con_resultado=True, por_dia=1)
    ok, msg = escuela.VERIFICACIONES["disciplina_fondeada"]()
    assert ok is True, msg


def test_disciplina_fondeada_bloquea_sobreoperar(db_tmp):
    # 12 revisadas con stop pero 6 el mismo día → sobreoperar detectado
    _crear_diario(con_filas=12, con_stop_obj=True, con_resultado=True, por_dia=6)
    ok, msg = escuela.VERIFICACIONES["disciplina_fondeada"]()
    assert ok is False and "día con 6" in msg


def test_escuela_completa(db_tmp, monkeypatch):
    _crear_diario(con_filas=12, con_stop_obj=True, con_resultado=True, por_dia=1)
    # la verificación de idea usa storage real → forzarla verde en el test
    monkeypatch.setitem(escuela.VERIFICACIONES, "idea_validada", lambda: (True, "ok (test)"))
    for _ in escuela.LECCIONES:
        ok, msg = escuela.completar()
        assert ok, msg
    assert escuela.leccion_actual() is None
    ok, msg = escuela.completar()
    assert ok is False and "completa" in msg
