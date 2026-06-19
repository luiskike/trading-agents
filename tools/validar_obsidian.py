"""validar_obsidian — valida que las decisiones de Auto-ObsidianContexto sean
consistentes con el contenido curado del vault, y que ese contenido siga
representando la evidencia real acumulada en producción.

Corre dos chequeos deterministas (sin LLM, sin costo de API — comparación de
datos estructurados, no razonamiento en lenguaje natural):

1. CONTRADICCIONES LÓGICAS — para cada cierre Auto-ObsidianContexto, ¿la
   estrategia que el motor citó como "adversa" está realmente (comparación
   EXACTA) en la lista "Estrategias que fallan" del régimen citado en
   Wiki/regimenes-de-mercado.md? Si no, el motor cerró una posición citando
   una razón que el propio vault no respalda — exactamente la clase de bug
   de substring matching ("EMA" ⊂ "SUPPLYDEMAND") corregido el 2026-06-08
   (cerró 7 operaciones ganadoras de SupplyDemand de forma prematura).

   Nota: la primera corrida de este validador SEÑALARÁ esas 7 operaciones
   históricas (#9, #18, #21-25) — son el bug ya conocido y ya corregido en
   background_engine.py. Quedan registradas en el estado y no se repiten;
   sirven como prueba de que el validador detecta esta clase de problema.
   Si vuelven a aparecer contradicciones en operaciones NUEVAS, el bug
   reapareció (regresión) y amerita revisión inmediata.

2. CONTENIDO DESACTUALIZADO — para cada combo (estrategia, régimen) con
   suficientes operaciones cerradas, ¿el win rate real coincide con lo que
   el vault dice ("funciona" / "falla" / no mencionado)? El régimen de cada
   operación se obtiene correlacionando su fecha de apertura con la salida
   más reciente de RegimeAgent en `agent_outputs` — dato 100% estructurado,
   sin parsear markdown de notas individuales (que demostró tener formatos
   inconsistentes entre operaciones antiguas y nuevas).

   Cuando encuentra algo, agrega una línea "📝 Datos para la nota:" con un
   resumen ya formateado (ops, win/loss, win rate, neto, IDs) — NO es prosa
   generada por LLM (eso costaría API y podría alucinar), son los mismos
   números verificados listos para copiar al redactar la corrección. La
   redacción final y la decisión de editar el vault siguen siendo humanas.

Avisa por Telegram solo los hallazgos NUEVOS respecto a la corrida anterior
(estado en storage/validar_obsidian_state.json) — para no generar ruido.
Es de SOLO LECTURA: no escribe en el vault ni en config.yaml. Las
correcciones de contenido siguen siendo decisión humana, igual que con el
MCP server (ver memoria project_mcp_server_atlas).

Uso manual:  venv\\Scripts\\python.exe tools\\validar_obsidian.py
Programado:  pensado para correr a diario vía APScheduler (ver
             background_engine.py::_ejecutar_validar_obsidian)
"""

import json
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.obsidian_consultor import ObsidianConsultor
from core.telegram_notifier import send_telegram
from data.db import connect

logger = logging.getLogger("ATLAS")

BASE = Path(__file__).parent.parent
STATE_PATH = BASE / "storage" / "validar_obsidian_state.json"

# Mínimo de operaciones cerradas para que un combo (estrategia, régimen)
# tenga muestra suficiente como para comparar contra el vault sin ruido.
MIN_OPS_PARA_EVALUAR = 5
WIN_RATE_ALTO = 0.60  # por encima de esto, "falla" en el vault es sospechoso
WIN_RATE_BAJO = 0.40  # por debajo de esto, "funciona" en el vault es sospechoso

_RAZON_RE = re.compile(
    r"r[ée]gimen\s+(\w+)\s+hist[oó]ricamente adverso para\s+([\w&]+)",
    re.IGNORECASE,
)


# ── Régimen al momento de apertura — vía agent_outputs (estructurado, sin MD) ──


def _regimen_en_apertura(conn, fecha_apertura: str) -> str | None:
    """Régimen que reportó RegimeAgent más cerca (y no después) de la apertura."""
    row = conn.execute(
        "SELECT output_json FROM agent_outputs "
        "WHERE agent_name LIKE '%egime%' AND timestamp <= ? "
        "ORDER BY timestamp DESC LIMIT 1",
        (fecha_apertura,),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row[0]).get("regimen")
    except Exception:
        return None


# ── Chequeo 1 — contradicciones lógicas en los cierres ya ejecutados ──────────


def _verificar_contradicciones(conn, consultor: ObsidianConsultor) -> dict[str, str]:
    hallazgos: dict[str, str] = {}
    rows = conn.execute(
        "SELECT id, estrategia_principal, razon_salida, pnl FROM trades "
        "WHERE autonoma=1 AND motivo_cierre='Auto-ObsidianContexto' "
        "AND razon_salida IS NOT NULL ORDER BY id"
    ).fetchall()

    for tid, estrategia, razon, pnl in rows:
        m = _RAZON_RE.search(razon or "")
        if not m:
            continue
        regimen_citado = m.group(1).upper()
        estrategia_citada = m.group(2).upper()

        ctx = consultor.contexto_regimen(regimen_citado)
        if estrategia_citada not in [s.upper() for s in ctx["fallan"]]:
            clave = f"contradiccion:{tid}"
            hallazgos[clave] = (
                f"⚠️ Op #{tid} ({estrategia}, ${float(pnl):+,.2f}): se cerró citando "
                f'"régimen {regimen_citado} adverso para {estrategia_citada}", pero '
                f"Wiki/regimenes-de-mercado.md NO lista a {estrategia_citada} en "
                f"'Estrategias que fallan' para {regimen_citado} "
                f"(ahí fallan: {', '.join(ctx['fallan']) or '—'}). "
                f"Contradicción lógica entre lo que el motor citó y lo que dice "
                f"el vault — revisar el matching en background_engine.py."
            )
    return hallazgos


# ── Chequeo 2 — ¿el contenido curado sigue representando la evidencia real? ──


def _propuesta_texto(
    estrategia: str,
    regimen: str,
    ops: list[tuple[int, float]],
    wins: int,
    losses: int,
    wr: float,
    neto: float,
) -> str:
    """Resumen de datos verificados, listo para copiar al redactar la nota del
    vault — NO es prosa generada (eso requeriría un LLM); son los mismos
    números que ya verificó el chequeo, formateados para ahorrar el primer
    borrador. La redacción final sigue siendo decisión humana."""
    detalle = ", ".join(f"#{i} {p:+,.2f}" for i, p in ops)
    return (
        f'"{estrategia} en {regimen}: {len(ops)} ops cerradas → '
        f"{wins}W/{losses}L (WR {wr:.0%}), neto ${neto:+,.2f} — "
        f'{detalle}"'
    )


def _verificar_contenido_desactualizado(conn, consultor: ObsidianConsultor) -> dict[str, str]:
    hallazgos: dict[str, str] = {}
    rows = conn.execute(
        "SELECT id, estrategia_principal, fecha_apertura, pnl FROM trades "
        "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
        "AND estrategia_principal IS NOT NULL ORDER BY id"
    ).fetchall()

    combos: dict[tuple[str, str], list[tuple[int, float]]] = {}
    for tid, estrategia, fecha_apertura, pnl in rows:
        regimen = _regimen_en_apertura(conn, fecha_apertura)
        if not regimen:
            continue
        combos.setdefault((estrategia.upper(), regimen), []).append((tid, float(pnl)))

    contexto_cache: dict[str, dict] = {}

    for (estrategia, regimen), ops in combos.items():
        if len(ops) < MIN_OPS_PARA_EVALUAR:
            continue
        pnls = [p for _, p in ops]
        wins = sum(1 for p in pnls if p > 0)
        losses = len(pnls) - wins
        wr = wins / len(pnls)
        neto = sum(pnls)
        propuesta = _propuesta_texto(estrategia, regimen, ops, wins, losses, wr, neto)

        if regimen not in contexto_cache:
            contexto_cache[regimen] = consultor.contexto_regimen(regimen)
        ctx = contexto_cache[regimen]
        funciona = estrategia in ctx["funcionan"]
        falla = estrategia in ctx["fallan"]
        clave = f"desactualizado:{estrategia}:{regimen}"

        if funciona and wr <= WIN_RATE_BAJO:
            hallazgos[clave] = (
                f"📉 {estrategia} en {regimen}: el vault dice que 'funciona', pero "
                f"de {len(pnls)} operaciones reales el win rate es {wr:.0%} "
                f"(neto ${neto:+,.2f}). Posible contenido desactualizado — revisar.\n"
                f"   📝 Datos para la nota: {propuesta}"
            )
        elif falla and wr >= WIN_RATE_ALTO:
            hallazgos[clave] = (
                f"📈 {estrategia} en {regimen}: el vault dice que 'falla', pero "
                f"de {len(pnls)} operaciones reales el win rate es {wr:.0%} "
                f"(neto ${neto:+,.2f}). Posible contenido desactualizado — "
                f"¿se están cerrando posiciones ganadoras por una razón equivocada?\n"
                f"   📝 Datos para la nota: {propuesta}"
            )
        elif not funciona and not falla and (wr <= WIN_RATE_BAJO or wr >= WIN_RATE_ALTO):
            hallazgos[clave] = (
                f"❓ {estrategia} en {regimen}: no aparece clasificada en el vault "
                f"({len(pnls)} operaciones, win rate {wr:.0%}, neto ${neto:+,.2f}) "
                f"pese a tener un patrón claro — posible gap de contenido.\n"
                f"   📝 Datos para la nota: {propuesta}"
            )

    return hallazgos


# ── Estado — para avisar solo hallazgos nuevos, sin repetir ruido ────────────


def _cargar_estado() -> set[str]:
    try:
        return set(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("activos", []))
    except Exception:
        return set()


def _guardar_estado(claves_activas: set[str]):
    STATE_PATH.write_text(
        json.dumps({"activos": sorted(claves_activas)}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


# ── Punto de entrada ──────────────────────────────────────────────────────────


def validar() -> dict:
    """Corre los dos chequeos y avisa por Telegram solo los hallazgos NUEVOS
    (los que no estaban activos en la corrida anterior). Si un hallazgo se
    resuelve (p.ej. se corrige el contenido o el win rate se normaliza),
    desaparece del estado — y si reaparece más adelante, vuelve a avisar.
    Retorna un resumen para impresión/log. NO modifica el vault ni config."""
    consultor = ObsidianConsultor()
    if not consultor.disponible:
        logger.info("validar_obsidian: vault no disponible — omitido")
        return {"disponible": False, "hallazgos": {}, "nuevos": {}}

    with connect() as conn:
        hallazgos = {
            **_verificar_contradicciones(conn, consultor),
            **_verificar_contenido_desactualizado(conn, consultor),
        }

    activos_antes = _cargar_estado()
    claves_actuales = set(hallazgos)
    nuevas_claves = claves_actuales - activos_antes
    nuevos = {k: hallazgos[k] for k in nuevas_claves}

    if nuevos:
        mensajes = list(nuevos.values())
        mensaje = (
            "🔍 <b>Validador Obsidian — hallazgos nuevos</b>\n\n"
            + "\n\n".join(mensajes[:5])
            + (f"\n\n…y {len(mensajes) - 5} más (ver log)" if len(mensajes) > 5 else "")
            + "\n\n<i>Solo lectura — revisar manualmente, no se modificó nada.</i>"
        )
        send_telegram(mensaje)
        logger.warning("validar_obsidian: %d hallazgo(s) nuevo(s)", len(nuevos))
        for h in mensajes:
            logger.warning("validar_obsidian: %s", h)
    else:
        logger.info(
            "validar_obsidian: sin hallazgos nuevos (%d activos sin cambios)", len(claves_actuales)
        )

    _guardar_estado(claves_actuales)
    return {"disponible": True, "hallazgos": hallazgos, "nuevos": nuevos}


if __name__ == "__main__":
    # La consola de Windows usa cp1252 por defecto — no puede imprimir emojis.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    resultado = validar()
    if not resultado["disponible"]:
        print("Vault de Obsidian no disponible — nada que validar.")
    elif not resultado["hallazgos"]:
        print("✅ Sin hallazgos — el contenido del vault es consistente con la evidencia real.")
    else:
        print(
            f"\n{len(resultado['hallazgos'])} hallazgo(s) total(es), "
            f"{len(resultado['nuevos'])} nuevo(s) (recién avisados por Telegram):\n"
        )
        for clave, msg in resultado["hallazgos"].items():
            marca = "🆕" if clave in resultado["nuevos"] else "  "
            print(f"{marca} {msg}\n")
