"""Tests de la migración de trailing_stop.resultados a storage/ (runtime state).

registrar_resultado ya no debe reescribir config.yaml (yaml.dump borraba todos
los comentarios en cada trade cerrado); acumula en storage/trailing_resultados.json.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import core.trailing_experimentador as te


def _con_rutas_tmp(tmp_path, monkeypatch, cfg_texto: str, res_json: dict | None):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(cfg_texto, encoding="utf-8")
    res = tmp_path / "trailing_resultados.json"
    if res_json is not None:
        res.write_text(json.dumps(res_json), encoding="utf-8")
    monkeypatch.setattr(te, "_CFG_PATH", cfg)
    monkeypatch.setattr(te, "_RES_PATH", res)
    return cfg, res


def test_registrar_no_reescribe_config(tmp_path, monkeypatch):
    texto = "# comentario que debe sobrevivir\ntrailing_stop:\n  modo: fijo\n  nivel_actual: 100\n"
    cfg, res = _con_rutas_tmp(tmp_path, monkeypatch, texto, res_json={})

    te.TrailingExperimentador().registrar_resultado(
        trade_id=1, nivel=100, pnl=50.0, max_ganancia=30.0
    )

    assert cfg.read_text(encoding="utf-8") == texto  # config intacto, comentario vivo
    datos = json.loads(res.read_text(encoding="utf-8"))
    assert datos["nivel_100"]["ops"] == 1
    assert datos["nivel_100"]["pnl_total"] == 50.0


def test_migra_desde_config_si_no_hay_json(tmp_path, monkeypatch):
    texto = (
        "trailing_stop:\n"
        "  modo: fijo\n"
        "  resultados:\n"
        "    nivel_100:\n"
        "      ops: 7\n"
        "      pnl_total: -10.0\n"
    )
    _, res = _con_rutas_tmp(tmp_path, monkeypatch, texto, res_json=None)

    datos = te.leer_resultados()
    assert datos["nivel_100"]["ops"] == 7
    assert res.exists()  # migración una sola vez → JSON creado


def test_acumula_sobre_lo_migrado(tmp_path, monkeypatch):
    _con_rutas_tmp(
        tmp_path,
        monkeypatch,
        "trailing_stop:\n  modo: fijo\n",
        res_json={
            "nivel_100": {
                "ops": 39,
                "pnl_total": -920.5,
                "pnl_promedio": -23.6,
                "max_ganancia_total_pts": 980.75,
                "ganancia_capturada_pct": -46.9,
            }
        },
    )

    te.TrailingExperimentador().registrar_resultado(
        trade_id=2, nivel=100, pnl=20.5, max_ganancia=15.0
    )
    datos = te.leer_resultados()
    assert datos["nivel_100"]["ops"] == 40
    assert datos["nivel_100"]["pnl_total"] == -900.0
