"""Prueba del helper puro del formulario 'Valida mi idea' (ui/profesor_app.py).
Solo la conversión de valores — la GUI no se instancia."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from ui.profesor_app import _idea_kwargs  # noqa: E402


def test_formulario_completo():
    kwargs = _idea_kwargs(
        {
            "setup": "vwap",
            "lado": "BUY",
            "dias": "jue,vie",
            "alineado": "a favor",
            "rango_min": "40",
            "rango_max": "",
            "vol_rel_min": "1,5",  # coma decimal aceptada
            "cruces_max": "2",
        }
    )
    assert kwargs == {
        "lado": "BUY",
        "dias": "jue,vie",
        "alineado": True,
        "rango_min": 40.0,
        "rango_max": None,
        "vol_rel_min": 1.5,
        "cruces_max": 2,
        "setup": "vwap",
    }


def test_formulario_vacio_no_filtra():
    kwargs = _idea_kwargs({"lado": "ambos", "alineado": "indiferente"})
    assert kwargs["lado"] is None
    assert kwargs["alineado"] is None
    assert kwargs["dias"] is None
    assert kwargs["setup"] == "orb"
    # y es compatible con parsear_idea (spec sin filtros)
    from training.validar_idea import parsear_idea

    spec = parsear_idea("x", **kwargs)
    assert "sin filtros" in spec.descripcion()


def test_en_contra_y_valor_invalido():
    assert _idea_kwargs({"alineado": "en contra"})["alineado"] is False
    with pytest.raises(ValueError):
        _idea_kwargs({"rango_min": "abc"})
