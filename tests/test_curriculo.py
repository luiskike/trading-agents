"""Tests del currículo de habilidades (Fase B): evaluación por habilidad, agregación de
progreso y selección del foco. Lógica pura, sin DB."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.curriculo import (  # noqa: E402
    HABILIDADES,
    evaluar_habilidades,
    progreso_curriculo,
    render_curriculo,
    siguiente_foco,
)


def _dec(
    direccion="BUY",
    regimen="RANGO_LATERAL",
    consenso="MIXTO",
    fric="",
    entry=100.0,
    inval=99.0,
    obj=102.0,
    mae=1.0,
    toco_inval=0,
    ts="2026-06-26T15:00:00",
    tesis="",
):
    return {
        "direccion": direccion,
        "regimen": regimen,
        "consenso": consenso,
        "fricciones": fric,
        "precio_entrada": entry,
        "invalidacion": inval,
        "objetivo": obj,
        "mae_pts": mae,
        "toco_invalidacion": toco_inval,
        "ts_utc": ts,
        "tesis": tesis,
    }


def test_gestion_riesgo_sin_stop_es_mala():
    ev = evaluar_habilidades(_dec(inval=None))
    assert ev["gestion_riesgo_rr"] is False


def test_gestion_riesgo_rr_bajo_es_mala_y_alto_es_buena():
    # entry 100, stop 99 (risk 1), obj 101 (reward 1) → R:R 1.0 < 1.5
    assert evaluar_habilidades(_dec(entry=100, inval=99, obj=101))["gestion_riesgo_rr"] is False
    # obj 102 (reward 2) → R:R 2.0
    assert evaluar_habilidades(_dec(entry=100, inval=99, obj=102))["gestion_riesgo_rr"] is True


def test_lectura_regimen_contra_tendencia_es_mala():
    ev = evaluar_habilidades(_dec(direccion="BUY", regimen="TENDENCIA_BAJISTA_FUERTE"))
    assert ev["lectura_regimen"] is False
    ev2 = evaluar_habilidades(_dec(direccion="SELL", regimen="TENDENCIA_BAJISTA_FUERTE"))
    assert ev2["lectura_regimen"] is True  # a favor de la tendencia


def test_disciplina_stop_solo_aplica_si_se_toco():
    # no se tocó el stop → no evaluable
    assert evaluar_habilidades(_dec(toco_inval=0))["disciplina_stop"] is None
    # se tocó y MAE dentro de 1.5× la distancia → bien (entry 100, stop 99 → dist 1, mae 1.2)
    assert (
        evaluar_habilidades(_dec(entry=100, inval=99, mae=1.2, toco_inval=1))["disciplina_stop"]
        is True
    )
    # se tocó pero MAE se desbordó (mae 5 >> 1.5) → mal
    assert (
        evaluar_habilidades(_dec(entry=100, inval=99, mae=5.0, toco_inval=1))["disciplina_stop"]
        is False
    )


def test_anti_sobreoperar_por_dia():
    assert evaluar_habilidades(_dec(), ops_ese_dia=3)["anti_sobreoperar"] is True
    assert evaluar_habilidades(_dec(), ops_ese_dia=4)["anti_sobreoperar"] is False


def test_tesis_vaga_marca_tesis_clara_mala():
    assert evaluar_habilidades(_dec(fric="tu tesis es muy corta/vaga"))["tesis_clara"] is False
    assert evaluar_habilidades(_dec(fric=""))["tesis_clara"] is True


def test_progreso_y_foco_apunta_a_la_peor():
    # 3 decisiones contra-tendencia (lectura_regimen mala) + buena gestión de riesgo
    ds = [
        _dec(direccion="BUY", regimen="TENDENCIA_BAJISTA_FUERTE", entry=100, inval=98, obj=104),
        _dec(direccion="BUY", regimen="TENDENCIA_BAJISTA_FUERTE", entry=100, inval=98, obj=104),
        _dec(direccion="BUY", regimen="TENDENCIA_BAJISTA_FUERTE", entry=100, inval=98, obj=104),
    ]
    prog = progreso_curriculo(ds)
    by = {h["id"]: h for h in prog["habilidades"]}
    assert by["lectura_regimen"]["pct"] == 0.0  # todas contra-tendencia
    assert by["gestion_riesgo_rr"]["pct"] == 1.0  # R:R 3.0 en todas
    foco = siguiente_foco(prog)
    assert foco["id"] == "lectura_regimen"  # la peor


def test_anclaje_niveles_por_tesis():
    # tesis que nombra un ancla → bien
    ev = evaluar_habilidades(_dec(tesis="rebote en el VWAP con retest del soporte de apertura"))
    assert ev["anclaje_niveles"] is True
    # tesis sin ningún nivel de referencia → mal (opinión sin ancla)
    ev2 = evaluar_habilidades(_dec(tesis="creo que esto sube fuerte hoy"))
    assert ev2["anclaje_niveles"] is False


def test_estructura_sesion_por_hora_et():
    # 15:00 UTC = 11:00 ET → dentro de la mañana RTH
    assert evaluar_habilidades(_dec(ts="2026-06-26T15:00:00"))["estructura_sesion"] is True
    # 17:00 UTC = 13:00 ET → lunch, mal
    assert evaluar_habilidades(_dec(ts="2026-06-26T17:00:00"))["estructura_sesion"] is False
    # 03:00 UTC = 23:00 ET → overnight, mal
    assert evaluar_habilidades(_dec(ts="2026-06-26T03:00:00"))["estructura_sesion"] is False
    # timestamp roto → no aplica
    assert evaluar_habilidades(_dec(ts="no-es-fecha"))["estructura_sesion"] is None


def test_render_y_vacio():
    prog = progreso_curriculo([])
    txt = render_curriculo(prog, dias=30)
    assert "CURRÍCULO" in txt
    assert "Habilidad a trabajar" in txt or "Aún no hay decisiones" in txt
    # todas las habilidades del catálogo aparecen
    for h in HABILIDADES:
        assert h["nombre"] in txt
