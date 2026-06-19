"""Pruebas del profesor en tiempo real: learning loop (4 cuadrantes proceso×resultado)
y smoke del coaching. Usa datos reales de market_data; se salta si no hay suficientes
(p. ej. en CI sin la DB). No borra decisiones ajenas: solo limpia las que inserta.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.profesor_tiempo_real import ProfesorTiempoReal  # noqa: E402
from data.db import connect  # noqa: E402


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
