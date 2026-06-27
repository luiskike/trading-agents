"""Pruebas del profesor en tiempo real: learning loop (4 cuadrantes proceso×resultado)
y smoke del coaching. Usa datos reales de market_data; se salta si no hay suficientes
(p. ej. en CI sin la DB). No borra decisiones ajenas: solo limpia las que inserta.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.profesor_tiempo_real import (  # noqa: E402
    ProfesorTiempoReal,
    _agregar_decisiones,
    _clasificar_decision,
    _focos_semana,
    _render_reporte,
)
from data.db import connect  # noqa: E402


def _dec(
    estado="revisada",
    direccion="BUY",
    regimen="RANGO_LATERAL",
    resultado="objetivo alcanzado",
    n_fric=0,
    fric="",
    entry=100.0,
    inval=99.0,
    obj=102.0,
    mfe=3.0,
    mae=1.0,
    ts="2026-06-26T15:00:00",
):
    return {
        "estado": estado,
        "direccion": direccion,
        "regimen": regimen,
        "resultado": resultado,
        "n_fricciones": n_fric,
        "fricciones": fric,
        "precio_entrada": entry,
        "invalidacion": inval,
        "objetivo": obj,
        "mfe_pts": mfe,
        "mae_pts": mae,
        "ts_utc": ts,
    }


def test_clasificar_cuadrantes():
    # favorable + sin fricción → sólido
    assert (
        _clasificar_decision(_dec(resultado="objetivo alcanzado", n_fric=0))["cuadrante"]
        == "solido"
    )
    # favorable + con fricción → suerte
    assert (
        _clasificar_decision(_dec(resultado="objetivo alcanzado", n_fric=1))["cuadrante"]
        == "suerte"
    )
    # adverso + sin fricción → pérdida de buen proceso
    assert (
        _clasificar_decision(_dec(resultado="invalidación tocada", n_fric=0))["cuadrante"]
        == "perdida_buen_proceso"
    )
    # adverso + con fricción → fricción materializada
    assert (
        _clasificar_decision(_dec(resultado="invalidación tocada", n_fric=1))["cuadrante"]
        == "friccion_materializada"
    )


def test_clasificar_neto_sin_resolver():
    assert (
        _clasificar_decision(_dec(resultado="sin resolver en 6h (neto +3.2 pts)"))["favorable"]
        is True
    )
    assert (
        _clasificar_decision(_dec(resultado="sin resolver en 6h (neto -4.0 pts)"))["favorable"]
        is False
    )


def test_clasificar_contra_tendencia_y_rr():
    c = _clasificar_decision(
        _dec(direccion="BUY", regimen="TENDENCIA_BAJISTA_FUERTE", entry=100, inval=98, obj=104)
    )
    assert c["contra_tendencia"] is True
    assert abs(c["rr"] - 2.0) < 1e-9  # reward 4 / risk 2
    assert _clasificar_decision(_dec(inval=None))["sin_stop"] is True


def test_agregar_y_focos_detecta_contra_tendencia():
    # 3 de 4 decisiones contra-tendencia (>30%) → foco debe mencionarlo
    ds = [
        _dec(
            direccion="SELL",
            regimen="TENDENCIA_ALCISTA_FUERTE",
            resultado="invalidación tocada",
            n_fric=1,
            fric="contra-tendencia",
        ),
        _dec(
            direccion="SELL",
            regimen="TENDENCIA_ALCISTA_FUERTE",
            resultado="invalidación tocada",
            n_fric=1,
            fric="contra-tendencia",
        ),
        _dec(
            direccion="BUY",
            regimen="TENDENCIA_BAJISTA_FUERTE",
            resultado="objetivo alcanzado",
            n_fric=1,
            fric="contra-tendencia",
        ),
        _dec(direccion="BUY", regimen="RANGO_LATERAL", resultado="objetivo alcanzado", n_fric=0),
    ]
    r = _agregar_decisiones(ds)
    assert r["n_revisadas"] == 4
    assert r["contra_tendencia"] == 3
    focos = _focos_semana(r)
    assert any("contra-tendencia" in f.lower() for f in focos)


def test_agregar_sin_stop_y_render():
    ds = [_dec(inval=None, resultado="sin resolver en 6h (neto +1.0 pts)")]
    r = _agregar_decisiones(ds)
    assert r["sin_stop"] == 1
    txt = _render_reporte(r, dias=7)
    assert "PRÁCTICA DELIBERADA" in txt
    assert "Foco de la semana" in txt
    assert any("invalidación" in f.lower() for f in _focos_semana(r))


def test_reporte_vacio_no_rompe():
    r = _agregar_decisiones([])
    txt = _render_reporte(r, dias=7)
    assert "0" in txt  # 0 decisiones
    assert _focos_semana(r)  # da una guía aunque no haya datos


def _velas_recientes(n=300):
    try:
        with connect() as c:
            return c.execute(
                "SELECT timestamp, close FROM market_data WHERE interval='1m' "
                "ORDER BY timestamp DESC LIMIT ?",
                (n,),
            ).fetchall()
    except Exception:
        return []


@pytest.fixture
def prof():
    return ProfesorTiempoReal()


def test_coaching_no_predice(prof):
    """El coaching debe dar contexto y un disclaimer explícito de que NO es predicción."""
    rows = _velas_recientes(1)
    if not rows:
        pytest.skip("sin market_data disponible")
    cap = prof.coaching_actual()
    assert "Contexto" in cap
    assert "NO es una predicción" in cap or "no es una señal" in cap.lower()


def test_evaluar_sin_stop_avisa(prof):
    rows = _velas_recientes(1)
    if not rows:
        pytest.skip("sin market_data disponible")
    txt = prof.evaluar_propuesta(
        "BUY", "tesis suficientemente larga para no ser vaga", invalidacion=None
    )
    assert "No definiste invalidación" in txt
    _limpiar_ultima()


def test_learning_loop_cuatro_cuadrantes(prof):
    """Inserta 4 decisiones históricas (datos reales) forzando cada cuadrante y verifica
    la lección. Cuadrantes: favorable/adverso × con/sin fricción."""
    rows = _velas_recientes(300)
    if len(rows) < 60:
        pytest.skip("market_data insuficiente para el test del learning loop")
    ts_et, entry = rows[250]
    entry = float(entry)
    ts_utc = datetime.fromisoformat(ts_et).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")

    def ins(direc, inval, obj, nfric, fric=""):
        with connect() as c:
            cur = c.execute(
                "INSERT INTO decisiones_profesor (ts_utc,direccion,tesis,precio_entrada,"
                "invalidacion,objetivo,regimen,consenso,fricciones,n_fricciones,estado) "
                "VALUES (?,?,?,?,?,?,?,?,?,?, 'abierta')",
                (
                    ts_utc,
                    direc,
                    "tesis test",
                    entry,
                    inval,
                    obj,
                    "RANGO_LATERAL",
                    "MIXTO",
                    fric,
                    nfric,
                ),
            )
            c.commit()
            return cur.lastrowid

    ids = {
        "fav_sin": ins("BUY", entry - 300, entry + 3, 0),
        "fav_con": ins("BUY", entry - 300, entry + 3, 1, "ruptura en rango (fakeout)"),
        "adv_sin": ins("BUY", entry - 3, entry + 300, 0),
        "adv_con": ins("BUY", entry - 3, entry + 300, 1, "ruptura en rango (fakeout)"),
    }
    try:
        revs = prof.revisar_decisiones(ventana_horas=6, min_edad_horas=0)
        by = {}
        import re

        for r in revs:
            m = re.search(r"#(\d+)", r)
            if m:
                by[int(m.group(1))] = r
        assert "PROCESO SÓLIDO" in by.get(ids["fav_sin"], "")
        assert "PESE a las fricciones" in by.get(ids["fav_con"], "")
        assert "BUEN proceso" in by.get(ids["adv_sin"], "")
        assert "MATERIALIZARON" in by.get(ids["adv_con"], "")
    finally:
        with connect() as c:
            c.executemany(
                "DELETE FROM decisiones_profesor WHERE id=?", [(i,) for i in ids.values()]
            )
            c.commit()


def _limpiar_ultima():
    """Borra la última decisión 'abierta' creada por un test de evaluación."""
    try:
        with connect() as c:
            row = c.execute(
                "SELECT id FROM decisiones_profesor WHERE estado='abierta' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                c.execute("DELETE FROM decisiones_profesor WHERE id=?", (row[0],))
                c.commit()
    except Exception:
        pass
