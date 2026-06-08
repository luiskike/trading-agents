"""Tests del parsing de ObsidianConsultor — protege Auto-ObsidianContexto,
el motivo de cierre que decide la mayoría de las operaciones autónomas de
ATLAS. Usan un vault temporal con notas controladas: si alguien cambia el
formato de las notas reales y rompe estas regex, el try/except de
ObsidianConsultor lo traga en silencio (vuelve "neutro") sin que nadie se
entere — estos tests existen para detectarlo antes de que llegue a producción.

Corren con: venv\\Scripts\\python.exe -m pytest tests/test_obsidian_consultor_parsing.py -v
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.obsidian_consultor import ObsidianConsultor


@pytest.fixture
def consultor(tmp_path):
    """ObsidianConsultor apuntando a un vault temporal y aislado."""
    c = ObsidianConsultor()
    c._vault = tmp_path
    ObsidianConsultor._cache.clear()  # cache es de clase — evita fugas entre tests
    return c


def _escribir(base: Path, rel: str, contenido: str):
    ruta = base / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8")
    return ruta


# ── disponible ────────────────────────────────────────────────────────────

def test_disponible_falso_si_vault_no_existe(tmp_path):
    c = ObsidianConsultor()
    c._vault = tmp_path / "no_existe"
    assert c.disponible is False


def test_disponible_true_si_vault_existe(consultor, tmp_path):
    assert consultor.disponible is True


# ── patron_similar ────────────────────────────────────────────────────────

OP_TEMPLATE = """# Operación {n}

| Campo | Valor |
|-------|-------|
| Dirección | {direccion} |
| Resultado | **{resultado}** |

Régimen: {regimen}

## Lección aprendida
{leccion}
"""


def _escribir_operaciones(base: Path, ops: list[tuple[str, str, str, str]]):
    """ops: lista de (direccion, resultado, regimen, leccion). Nombradas para orden cronológico."""
    for i, (direccion, resultado, regimen, leccion) in enumerate(ops, start=1):
        _escribir(
            base, f"Operaciones/op{i:03d}.md",
            OP_TEMPLATE.format(n=i, direccion=direccion, resultado=resultado,
                               regimen=regimen, leccion=leccion)
        )


def test_patron_similar_cuenta_wins_y_losses(consultor, tmp_path):
    _escribir_operaciones(tmp_path, [
        ("BUY",  "WIN",  "RANGO_LATERAL", "Entrar con confluencia fuerte"),
        ("BUY",  "WIN",  "RANGO_LATERAL", "Esperar pullback al VWAP"),
        ("BUY",  "LOSS", "RANGO_LATERAL", "No perseguir el precio"),
        ("BUY",  "WIN",  "RANGO_LATERAL", "Confirmar con volumen"),
        ("SELL", "WIN",  "RANGO_LATERAL", "irrelevante — otra dirección"),
    ])

    res = consultor._patron_similar_impl("BUY", "RANGO_LATERAL")
    assert res["total_ops"] == 4
    assert res["wins"] == 3
    assert res["losses"] == 1
    assert res["win_rate"] == pytest.approx(0.75)
    assert res["leccion"] == "Confirmar con volumen"  # última operación con lección


def test_patron_similar_filtra_por_direccion_y_regimen(consultor, tmp_path):
    _escribir_operaciones(tmp_path, [
        ("SELL", "WIN", "TENDENCIA_BAJISTA_FUERTE", "x"),
        ("BUY",  "WIN", "RANGO_LATERAL",            "y"),
    ])

    # Pide BUY/RANGO_LATERAL — solo debe contar la segunda operación
    res = consultor._patron_similar_impl("BUY", "RANGO_LATERAL")
    assert res["total_ops"] == 1


def test_patron_similar_neutro_si_pocas_ops(consultor, tmp_path):
    """Con menos de RECENCY_MIN ops coincidentes, debe devolver win_rate neutro (0.5)
    para no sesgar el umbral de signal_agent con una muestra insuficiente."""
    _escribir_operaciones(tmp_path, [("BUY", "WIN", "RANGO_LATERAL", "única lección")])

    res = consultor._patron_similar_impl("BUY", "RANGO_LATERAL")
    assert res["win_rate"] == 0.5
    assert res["leccion"] == "única lección"


def test_patron_similar_vault_vacio(consultor):
    res = consultor._patron_similar_impl("BUY", "RANGO_LATERAL")
    assert res == {"total_ops": 0, "wins": 0, "losses": 0,
                   "win_rate": 0.0, "leccion": ""}


# ── contexto_regimen — el que alimenta Auto-ObsidianContexto ─────────────

REGIMEN_MD = """# Regímenes de mercado

## TENDENCIA_ALCISTA_FUERTE

### Estrategias que funcionan
- VWAP
- ORB ← funciona muy bien aquí

### Estrategias que fallan
- SupplyDemand — las zonas se rompen sin rebotar
- EMA (desactivada)

### Qué hacer en este régimen
No entrar en SELL. Confiar en confluencia técnica fuerte.

## RANGO_LATERAL

### Estrategias que funcionan
- SupplyDemand
- VWAP

### Estrategias que fallan
- EMA

### Qué hacer en este régimen
Confiar más en VWAP y SupplyDemand. Stops ajustados.
"""


def test_contexto_regimen_parsea_funcionan_y_fallan(consultor, tmp_path):
    _escribir(tmp_path, "Wiki/regimenes-de-mercado.md", REGIMEN_MD)

    ctx = consultor._contexto_regimen_impl("TENDENCIA_ALCISTA_FUERTE")
    assert ctx["funcionan"] == ["VWAP", "ORB"]
    assert ctx["fallan"] == ["SUPPLYDEMAND", "EMA"]
    assert "no entrar en sell" in ctx["descripcion"].lower()


REGIMEN_MD_LISTA_COMA = """# Regímenes de mercado

## SOBREEXTENDIDO

### Estrategias que funcionan
- VWAP

### Estrategias que fallan
- EMA, FirstPullback, ORB

### Qué hacer en este régimen
Priorizar reversión.
"""


def test_contexto_regimen_separa_lista_con_comas(consultor, tmp_path):
    """Una línea puede listar varias estrategias separadas por comas
    ("- EMA, FirstPullback, ORB") en vez de un bullet por estrategia.
    Si el parser no las separa, "ORB" nunca aparece como elemento exacto
    de la lista y la comparación EXACTA de Auto-ObsidianContexto deja de
    reconocerlo como estrategia adversa — bug encontrado el 2026-06-08
    con validar_obsidian.py, justo después de corregir el matching por
    substring (la comparación EXACTA expuso este problema de formato
    que el matching por substring "toleraba" por accidente)."""
    _escribir(tmp_path, "Wiki/regimenes-de-mercado.md", REGIMEN_MD_LISTA_COMA)

    ctx = consultor._contexto_regimen_impl("SOBREEXTENDIDO")
    assert ctx["fallan"] == ["EMA", "FIRSTPULLBACK", "ORB"]
    assert "ORB" in ctx["fallan"]


def test_contexto_regimen_no_mezcla_secciones(consultor, tmp_path):
    """Es justo lo que dispara (o no) Auto-ObsidianContexto: si el parsing
    mezclara secciones, una estrategia podría aparecer como "falla" en un
    régimen donde en realidad funciona, y ATLAS cerraría posiciones de más."""
    _escribir(tmp_path, "Wiki/regimenes-de-mercado.md", REGIMEN_MD)

    ctx_alcista = consultor._contexto_regimen_impl("TENDENCIA_ALCISTA_FUERTE")
    ctx_lateral = consultor._contexto_regimen_impl("RANGO_LATERAL")

    assert "SUPPLYDEMAND" in ctx_alcista["fallan"]
    assert "SUPPLYDEMAND" not in ctx_lateral["fallan"]
    assert "SUPPLYDEMAND" in ctx_lateral["funcionan"]


def test_contexto_regimen_seccion_inexistente(consultor, tmp_path):
    _escribir(tmp_path, "Wiki/regimenes-de-mercado.md", REGIMEN_MD)
    ctx = consultor._contexto_regimen_impl("REGIMEN_QUE_NO_EXISTE")
    assert ctx == {"funcionan": [], "fallan": [], "descripcion": ""}


def test_contexto_regimen_archivo_ausente(consultor):
    ctx = consultor._contexto_regimen_impl("RANGO_LATERAL")
    assert ctx == {"funcionan": [], "fallan": [], "descripcion": ""}


# ── alerta_activa ─────────────────────────────────────────────────────────

ALERTAS_MD = """# Alertas importantes

## ALERTA 1 VOLATILIDAD
Estado actual: monitoreando — sin acción requerida

## ALERTA 2 MACRO
Estado actual: NFP el viernes — reducir tamaño de posición
"""


def test_alerta_activa_extrae_titulo_y_estado(consultor, tmp_path):
    _escribir(tmp_path, "Lecciones/alertas-importantes.md", ALERTAS_MD)
    alertas = consultor._alerta_activa_impl()
    assert alertas == [
        "ALERTA 1 VOLATILIDAD: monitoreando — sin acción requerida",
        "ALERTA 2 MACRO: NFP el viernes — reducir tamaño de posición",
    ]


def test_alerta_activa_sin_archivo(consultor):
    assert consultor._alerta_activa_impl() == []


# ── leccion_estrategia ────────────────────────────────────────────────────

ESTRATEGIAS_MD = """# Estrategias

## VWAP — Reversión a la media

### Resultados backtesting
| Métrica | Valor |
|---------|-------|
| Profit Factor | **2.54** |

### Cuándo funciona mejor
Mercado en RANGO_LATERAL, después de movimientos fuertes.

### Cuándo falla
Tendencias fuertes — el precio sigue alejándose del VWAP.
"""


def test_leccion_estrategia_extrae_pf_y_condiciones(consultor, tmp_path):
    _escribir(tmp_path, "Wiki/estrategias-atlas.md", ESTRATEGIAS_MD)
    out = consultor._leccion_estrategia_impl("VWAP")
    assert out["profit_factor"] == pytest.approx(2.54)
    assert "rango_lateral" in out["cuando_funciona"].lower()
    assert "tendencias fuertes" in out["cuando_falla"].lower()


def test_leccion_estrategia_no_encontrada(consultor, tmp_path):
    _escribir(tmp_path, "Wiki/estrategias-atlas.md", ESTRATEGIAS_MD)
    out = consultor._leccion_estrategia_impl("EstrategiaInventada")
    assert out == {"profit_factor": None, "cuando_funciona": "", "cuando_falla": ""}
