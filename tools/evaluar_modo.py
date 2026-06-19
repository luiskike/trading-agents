"""evaluar_modo — verificador de criterios de promoción de modo (Vía B).

Calcula ops cerradas / win rate / profit factor de las operaciones autónomas y
los compara contra los umbrales documentados en contexto-para-claude.md §18:

  aprendizaje → transición:  200+ ops cerradas y WR > 52%
  transición  → real:        PF > 1.3

NO cambia `config.yaml` ni promueve el modo — esa decisión sigue siendo humana.
Cuando los criterios del modo actual se cumplen por primera vez, avisa por
Telegram y escribe una nota en el vault de Obsidian (Sesiones/) para que quede
registrado. Un archivo de estado (`storage/evaluar_modo_state.json`) evita
repetir el aviso en cada ejecución.

Uso manual:  venv\\Scripts\\python.exe tools\\evaluar_modo.py
Programado:  pensado para correr a diario (Task Scheduler o APScheduler)
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

from core.telegram_notifier import send_telegram
from data.db import connect

logger = logging.getLogger("ATLAS")

BASE = Path(__file__).parent.parent
_CFG_PATH = BASE / "config.yaml"
STATE_PATH = BASE / "storage" / "evaluar_modo_state.json"
VAULT_PATH = Path(r"C:\ATLAS-Knowledge")
SESIONES_DIR = VAULT_PATH / "Sesiones"

# Umbrales — contexto-para-claude.md §18
OPS_MIN_TRANSICION = 200
WR_MIN_TRANSICION = 52.0
PF_MIN_REAL = 1.3


def _modo_actual() -> str:
    cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
    return cfg.get("sistema", {}).get("modo_actual", "aprendizaje")


def calcular_metricas() -> dict:
    """Ops cerradas, WR y PF de las operaciones autónomas (todas, paper o real)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchall()
    pnls = [float(r[0]) for r in rows]
    total = len(pnls)
    wins = sum(1 for p in pnls if p > 0)
    ganancias = sum(p for p in pnls if p > 0)
    perdidas = sum(-p for p in pnls if p < 0)
    wr = (wins / total * 100) if total else 0.0
    pf = (ganancias / perdidas) if perdidas > 0 else float("inf")
    return {"ops": total, "wins": wins, "wr": wr, "pf": pf}


def _cargar_estado() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"alertado_transicion": False, "alertado_real": False}


def _guardar_estado(estado: dict):
    STATE_PATH.write_text(json.dumps(estado, indent=2), encoding="utf-8")


def _escribir_nota(titulo: str, cuerpo: str):
    try:
        SESIONES_DIR.mkdir(parents=True, exist_ok=True)
        hoy = datetime.now().strftime("%Y-%m-%d")
        ruta = SESIONES_DIR / f"{hoy}-criterio-{titulo}.md"
        ruta.write_text(cuerpo, encoding="utf-8")
        logger.info("evaluar_modo: nota escrita en %s", ruta)
    except Exception as exc:
        logger.error("evaluar_modo: no se pudo escribir nota en vault: %s", exc)


def evaluar() -> dict:
    """Calcula métricas, compara contra umbrales del modo actual y avisa
    (Telegram + nota en vault) la primera vez que se cumplen. Retorna un
    resumen para impresión/log. No modifica config.yaml."""
    modo = _modo_actual()
    m = calcular_metricas()
    estado = _cargar_estado()
    pf_str = f"{m['pf']:.2f}" if m["pf"] != float("inf") else "∞"

    resumen = {
        "modo_actual": modo,
        "ops": m["ops"],
        "wins": m["wins"],
        "wr": round(m["wr"], 1),
        "pf": m["pf"],
        "cumple": False,
        "objetivo": None,
    }

    if modo == "aprendizaje":
        cumple = m["ops"] >= OPS_MIN_TRANSICION and m["wr"] > WR_MIN_TRANSICION
        resumen["objetivo"] = "transición"
        resumen["cumple"] = cumple
        if cumple and not estado.get("alertado_transicion"):
            mensaje = (
                f"🎯 <b>ATLAS cumple criterios para pasar a modo TRANSICIÓN</b>\n"
                f"Operaciones cerradas: {m['ops']} (≥{OPS_MIN_TRANSICION})\n"
                f"Win Rate: {m['wr']:.1f}% (>{WR_MIN_TRANSICION}%)\n"
                f"Profit Factor: {pf_str}\n\n"
                f"Revisar manualmente antes de cambiar config.yaml → "
                f"sistema.modo_actual: transicion"
            )
            send_telegram(mensaje)
            _escribir_nota(
                "transicion",
                f"# Criterio cumplido — pasar a modo transición\n\n"
                f"**Fecha de detección:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
                f"## Métricas (operaciones autónomas cerradas)\n"
                f"- Operaciones: {m['ops']} (umbral: ≥{OPS_MIN_TRANSICION})\n"
                f"- Win Rate: {m['wr']:.1f}% (umbral: >{WR_MIN_TRANSICION}%)\n"
                f"- Profit Factor: {pf_str}\n\n"
                f"## Siguiente paso (decisión humana — NO automatizada)\n"
                f"Ver checklist pre-transición en `Wiki/plan-mejora-produccion-2026-06-08.md` "
                f"y §18 de `contexto-para-claude.md`:\n"
                f"1. Revisar manualmente las {m['ops']} operaciones (¿WR sostenido o suerte de muestra?)\n"
                f"2. `sistema.modo_actual: transicion`\n"
                f"3. `sistema.session_agent_activo: true`\n"
                f"4. Revisar `sistema.confianza_minima` (sugerido: 0.55)\n"
                f"5. Confirmar que las alertas de Telegram funcionan\n",
            )
            estado["alertado_transicion"] = True
            _guardar_estado(estado)

    elif modo == "transicion":
        cumple = m["pf"] > PF_MIN_REAL
        resumen["objetivo"] = "real"
        resumen["cumple"] = cumple
        if cumple and not estado.get("alertado_real"):
            mensaje = (
                f"🎯 <b>ATLAS cumple criterios para pasar a modo REAL (Apex)</b>\n"
                f"Profit Factor: {pf_str} (>{PF_MIN_REAL})\n"
                f"Operaciones: {m['ops']} | Win Rate: {m['wr']:.1f}%\n\n"
                f"Revisar manualmente antes de cambiar config.yaml → "
                f"sistema.modo_actual: real"
            )
            send_telegram(mensaje)
            _escribir_nota(
                "real",
                f"# Criterio cumplido — pasar a modo real (Apex)\n\n"
                f"**Fecha de detección:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
                f"## Métricas (operaciones autónomas cerradas en transición)\n"
                f"- Profit Factor: {pf_str} (umbral: >{PF_MIN_REAL})\n"
                f"- Operaciones: {m['ops']} | Win Rate: {m['wr']:.1f}%\n\n"
                f"## Siguiente paso (decisión humana — NO automatizada)\n"
                f"Ver checklist pre-real en `Wiki/plan-mejora-produccion-2026-06-08.md` "
                f"y §18 de `contexto-para-claude.md`:\n"
                f"1. Confirmar que `apex_reglas` se aplica correctamente (límites $1500/$2500, máx 1 contrato)\n"
                f"2. `sistema.modo_actual: real`\n"
                f"3. Verificar: ¿backups corriendo? ¿auto-arranque probado? ¿alertas probadas?\n"
                f"4. Considerar empezar con cuenta Apex en modo evaluación antes de capital propio\n",
            )
            estado["alertado_real"] = True
            _guardar_estado(estado)

    else:  # modo == "real" — ya está en el modo final, nada que evaluar
        resumen["objetivo"] = None

    return resumen


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    r = evaluar()
    pf_str = f"{r['pf']:.2f}" if r["pf"] != float("inf") else "∞"
    print(f"Modo actual: {r['modo_actual']}")
    print(
        f"Operaciones cerradas (autónomas): {r['ops']} | Wins: {r['wins']} | "
        f"WR: {r['wr']:.1f}% | PF: {pf_str}"
    )
    if r["objetivo"]:
        estado_txt = "CUMPLE ✅" if r["cumple"] else "no cumple aún"
        if r["objetivo"] == "transición":
            print(
                f"Objetivo: pasar a {r['objetivo']} → {estado_txt} "
                f"({r['ops']}/{OPS_MIN_TRANSICION} ops, WR {r['wr']:.1f}% / >{WR_MIN_TRANSICION}%)"
            )
        else:
            print(
                f"Objetivo: pasar a {r['objetivo']} → {estado_txt} (PF {pf_str} / >{PF_MIN_REAL})"
            )
    else:
        print("ATLAS ya está en modo 'real' — nada que evaluar.")
