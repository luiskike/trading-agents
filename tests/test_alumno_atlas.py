"""Tests de 'ATLAS como alumno': el motor decide, el profesor evalúa.

- calcular_fricciones: misma vara compartida humano/ATLAS + stop del lado equivocado.
- registrar_decisiones_atlas: barrido idempotente de trades autónomos.
- Aislamiento: las decisiones de ATLAS no contaminan métricas humanas (ventana, nudge).
"""

import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.db as db
from core.profesor_tiempo_real import ProfesorTiempoReal, calcular_fricciones

# ── calcular_fricciones ──────────────────────────────────────────────────────


def test_stop_lado_equivocado_buy():
    fr = calcular_fricciones(
        "BUY",
        "rebote en vwap",
        "RANGO_LATERAL",
        "—",
        1,
        hora_et=10.0,
        precio=100.0,
        invalidacion=101.0,
    )
    assert any("LADO EQUIVOCADO" in f for f in fr)


def test_stop_lado_correcto_sin_friccion():
    fr = calcular_fricciones(
        "BUY",
        "rebote en vwap",
        "RANGO_LATERAL",
        "—",
        1,
        hora_et=10.0,
        precio=100.0,
        invalidacion=99.0,
    )
    assert not any("LADO EQUIVOCADO" in f for f in fr)


def test_hora_et_parametrizada_lunch():
    fr = calcular_fricciones(
        "BUY", "rebote en vwap del dia", "RANGO_LATERAL", "—", 1, hora_et=12.5, precio=100.0
    )
    assert any("mediodía" in f for f in fr)


def test_paridad_contra_tendencia():
    fr = calcular_fricciones(
        "BUY", "rebote en soporte clave", "TENDENCIA_BAJISTA_FUERTE", "—", 1, hora_et=10.0
    )
    assert any("contra-tendencia" in f for f in fr)


# ── barrido registrar_decisiones_atlas (DB temporal) ─────────────────────────


def _db_tmp(tmp_path, monkeypatch):
    ruta = tmp_path / "t.db"
    monkeypatch.setattr(db, "DB_PATH", str(ruta))
    con = sqlite3.connect(ruta)
    con.execute(
        "CREATE TABLE trades (id INTEGER PRIMARY KEY, fecha_apertura TEXT, fecha_cierre TEXT, "
        "direccion TEXT, precio_entrada REAL, stop REAL, take REAL, razon_entrada TEXT, "
        "contexto_mercado TEXT, autonoma INTEGER)"
    )
    con.commit()
    con.close()
    return ruta


def _insertar_trade(ruta, tid, ts, direccion="SELL", entry=29741.0, stop=29981.0, take=29500.0):
    con = sqlite3.connect(ruta)
    con.execute(
        "INSERT INTO trades (id, fecha_apertura, direccion, precio_entrada, stop, take, "
        "razon_entrada, contexto_mercado, autonoma) VALUES (?,?,?,?,?,?,?,?,1)",
        (
            tid,
            ts,
            direccion,
            entry,
            stop,
            take,
            f"{direccion}: score técnico +0.15, régimen RANGO_LATERAL.",
            '{"regimen": "RANGO_LATERAL", "tendencia_1m": "BAJISTA", "tendencia_15m": "BAJISTA"}',
        ),
    )
    con.commit()
    con.close()


def test_barrido_registra_y_es_idempotente(tmp_path, monkeypatch):
    ruta = _db_tmp(tmp_path, monkeypatch)
    ahora = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    _insertar_trade(ruta, 1, ahora)

    prof = ProfesorTiempoReal()  # crea decisiones_profesor con autor/trade_id
    creados = prof.registrar_decisiones_atlas()
    assert len(creados) == 1

    con = sqlite3.connect(ruta)
    fila = con.execute(
        "SELECT autor, trade_id, direccion, regimen, n_fricciones FROM decisiones_profesor"
    ).fetchone()
    con.close()
    assert fila[0] == "atlas"
    assert fila[1] == 1
    assert fila[2] == "SELL"
    assert fila[3] == "RANGO_LATERAL"
    assert fila[4] >= 0

    # segundo barrido: no duplica
    assert prof.registrar_decisiones_atlas() == []


def test_decisiones_atlas_no_contaminan_metricas_humanas(tmp_path, monkeypatch):
    ruta = _db_tmp(tmp_path, monkeypatch)
    ahora = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    _insertar_trade(ruta, 1, ahora)

    prof = ProfesorTiempoReal()
    prof.registrar_decisiones_atlas()

    # la ventana humana (reporte/currículo) no ve la decisión de ATLAS
    assert prof._decisiones_ventana(dias=7) == []
    assert len(prof._decisiones_ventana(dias=7, autor="atlas")) == 1

    # el nudge tampoco: seguiría recordando practicar
    from core.nudge_practica import _stats_practica

    stats = _stats_practica(datetime.now(UTC))
    assert stats["hoy"] == 0
    assert stats["ultima"] is None
