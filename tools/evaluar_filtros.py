"""Evaluador de filtros de entrada contra señales contrafactuales.

Cada filtro del SignalAgent (umbral, tendencia_fuerte, presion_macro,
volumen_bajista, day_type_bajista, score_contradice, regimen_negativo,
obsidian_regimen, evento_macro, voto_contrario_fuerte...) bloquea señales
que quedan registradas en senales_contrafactuales con su bloqueado_por y el
precio 15/30/60 min después. Este módulo responde, con esos datos, la
pregunta que ningún filtro ha respondido hasta ahora: ¿las señales que
bloqueó habrían ganado o perdido?

Por cada motivo de bloqueo (y para las señales aprobadas, como referencia)
calcula el retorno medio en puntos A FAVOR de la dirección candidata a
15/30/60 min y el % de señales que a 30 min iban ganando. Un filtro cuyas
señales bloqueadas tienen retorno medio positivo está costando dinero y es
candidato a relajarse; uno con retorno negativo está protegiendo de verdad.

Escribe Wiki/filtros-vs-contrafactuales.md en el vault y
storage/evaluacion_filtros.json. Solo lectura sobre la DB: no modifica
config.yaml ni desactiva filtros — eso lo decide el humano.
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

logger = logging.getLogger("ATLAS")

MIN_MUESTRAS_FILTRO = 10  # mínimo de señales por motivo para opinar

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
_JSON_OUT = Path(__file__).parent.parent / "storage" / "evaluacion_filtros.json"


def _vault_path() -> Path | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        if cfg.get("obsidian", {}).get("activo", False):
            return Path(cfg["obsidian"]["vault_path"])
    except Exception:
        pass
    return None


def _cargar_senales():
    from data.db import connect

    with connect() as conn:
        return conn.execute(
            "SELECT candidato, senal_final, bloqueado_por, confianza, umbral, "
            "precio, precio_15m, precio_30m, precio_60m "
            "FROM senales_contrafactuales "
            "WHERE etiquetado=1 AND precio_30m IS NOT NULL"
        ).fetchall()


def evaluar() -> dict:
    """Agrega retornos por motivo de bloqueo y escribe el reporte.
    Devuelve dict {estado, n_senales, grupos}."""
    filas = _cargar_senales()
    if not filas:
        logger.info("evaluar_filtros: sin señales contrafactuales etiquetadas")
        return {"estado": "sin_datos", "n_senales": 0, "grupos": {}}

    grupos: dict[str, dict] = {}
    for cand, senal_final, bloq, _conf, _umbral, precio, p15, p30, p60 in filas:
        # Señal aprobada (operada) vs bloqueada por cada motivo
        clave = bloq or ("aprobada" if senal_final == cand else "otro")
        g = grupos.setdefault(
            clave,
            {
                "n": 0,
                "ret_15m": 0.0,
                "ret_30m": 0.0,
                "ret_60m": 0.0,
                "n_60m": 0,
                "ganando_30m": 0,
                "buy": 0,
                "sell": 0,
            },
        )
        signo = 1 if cand == "BUY" else -1
        g["n"] += 1
        g["buy" if cand == "BUY" else "sell"] += 1
        if p15 is not None:
            g["ret_15m"] += signo * (p15 - precio)
        g["ret_30m"] += signo * (p30 - precio)
        if signo * (p30 - precio) > 0:
            g["ganando_30m"] += 1
        if p60 is not None:
            g["ret_60m"] += signo * (p60 - precio)
            g["n_60m"] += 1

    resumen = {}
    for clave, g in grupos.items():
        n = g["n"]
        resumen[clave] = {
            "n": n,
            "buy": g["buy"],
            "sell": g["sell"],
            "ret_medio_15m_pts": round(g["ret_15m"] / n, 2),
            "ret_medio_30m_pts": round(g["ret_30m"] / n, 2),
            "ret_medio_60m_pts": (round(g["ret_60m"] / g["n_60m"], 2) if g["n_60m"] else None),
            "pct_ganando_30m": round(g["ganando_30m"] / n * 100, 1),
            # Veredicto solo con soporte suficiente. El retorno medio de lo
            # bloqueado es lo que el filtro "dejó pasar": positivo = el
            # filtro bloquea señales buenas (revisar); negativo = protege.
            "veredicto": _veredicto(clave, g["ret_30m"] / n, n),
        }

    resultado = {
        "estado": "ok",
        "generado": datetime.utcnow().isoformat(),
        "n_senales": len(filas),
        "grupos": resumen,
    }

    _JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    _JSON_OUT.write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    _escribir_vault(resultado)
    logger.info(
        "evaluar_filtros: %d señales en %d grupos — reporte generado", len(filas), len(resumen)
    )
    return resultado


def _veredicto(clave: str, ret_medio_30m: float, n: int) -> str:
    if n < MIN_MUESTRAS_FILTRO:
        return "datos insuficientes"
    if clave == "aprobada":
        return (
            "señal operada con edge a 30m"
            if ret_medio_30m > 2
            else "señal operada SIN edge a 30m"
            if ret_medio_30m < -2
            else "señal operada neutra a 30m"
        )
    if ret_medio_30m > 5:
        return "REVISAR: bloquea señales con retorno positivo"
    if ret_medio_30m < -5:
        return "protege: lo bloqueado habría perdido"
    return "neutro"


def _escribir_vault(resultado: dict):
    vault = _vault_path()
    if vault is None:
        return
    destino = vault / "Wiki" / "filtros-vs-contrafactuales.md"
    destino.parent.mkdir(parents=True, exist_ok=True)

    hoy = datetime.utcnow().strftime("%Y-%m-%d")
    lineas = [
        "# Filtros de entrada vs contrafactuales (automático)",
        "",
        f"Última actualización: {hoy} | Señales etiquetadas: {resultado['n_senales']}",
        "",
        "> Retorno medio en puntos A FAVOR de la dirección candidata para",
        "> las señales que cada filtro bloqueó. Retorno positivo = el filtro",
        "> bloqueó señales que habrían ganado (está costando dinero);",
        "> negativo = el filtro protege. 'aprobada' es la referencia: señales",
        "> que sí pasaron todos los filtros.",
        "",
        "| Motivo de bloqueo | N | BUY/SELL | 15m | 30m | 60m | % ganando 30m | Veredicto |",
        "|---|---|---|---|---|---|---|---|",
    ]
    orden = sorted(resultado["grupos"].items(), key=lambda kv: -kv[1]["n"])
    for clave, g in orden:
        r60 = f"{g['ret_medio_60m_pts']:+.1f}" if g["ret_medio_60m_pts"] is not None else "—"
        lineas.append(
            f"| {clave} | {g['n']} | {g['buy']}/{g['sell']} | "
            f"{g['ret_medio_15m_pts']:+.1f} | {g['ret_medio_30m_pts']:+.1f} | "
            f"{r60} | {g['pct_ganando_30m']:.0f}% | {g['veredicto']} |"
        )
    lineas += [
        "",
        "## Cómo leerlo",
        "",
        "- Un filtro con veredicto **REVISAR** y N alto es candidato a",
        "  relajarse o eliminarse — sus bloqueos tienen mejor retorno que",
        "  las señales aprobadas.",
        "- Cambios de filtros requieren decisión humana: este reporte no",
        "  modifica nada.",
    ]
    destino.write_text("\n".join(lineas), encoding="utf-8")
    logger.info("evaluar_filtros: reporte escrito en Wiki/filtros-vs-contrafactuales.md")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    r = evaluar()
    print(f"estado={r['estado']} n={r['n_senales']}")
    for clave, g in sorted(r.get("grupos", {}).items(), key=lambda kv: -kv[1]["n"]):
        print(
            f"  {clave:24s} n={g['n']:4d} ret30m={g['ret_medio_30m_pts']:+6.1f} "
            f"pts | {g['veredicto']}"
        )
