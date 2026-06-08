"""mcp_atlas_server — servidor MCP de solo lectura sobre el estado de ATLAS.

Expone el estado en vivo (heartbeat, trades abiertos/recientes, métricas de
desempeño, actividad reciente) para que Claude pueda consultarlo directamente
en sesiones futuras, sin pedir al usuario que corra scripts manuales.

Deliberadamente de SOLO LECTURA: no expone ninguna acción que modifique el
estado de ATLAS (abrir/cerrar trades, cambiar config, reiniciar el motor) —
opera una cuenta de Interactive Brokers sin supervisión constante y cualquier
acción de escritura debe pasar por revisión humana explícita.

Uso (registrar como servidor MCP local, transporte stdio):
    venv\\Scripts\\python.exe tools\\mcp_atlas_server.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml
from mcp.server.fastmcp import FastMCP

from data.db import connect, leer_heartbeat, obtener_trades_autonomos_abiertos

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"

mcp = FastMCP("atlas-trading")


def _cfg() -> dict:
    try:
        return yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


@mcp.tool()
def atlas_estado() -> dict:
    """Estado actual del motor ATLAS: modo de operación, último precio visto,
    timestamp de la última vela procesada, y estado de la conexión a IB
    (a través del heartbeat). Útil como primer chequeo de salud del sistema."""
    hb = leer_heartbeat() or {}
    cfg = _cfg()
    return {
        "modo_actual":        cfg.get("sistema", {}).get("modo_actual"),
        "ultimo_ciclo":       hb.get("ultimo_ciclo"),
        "ultimo_precio":      hb.get("ultimo_precio"),
        "ultima_vela":        hb.get("ultima_vela"),
        "ciclos_completados": hb.get("ciclos_completados"),
        "estado":             hb.get("estado"),
    }


@mcp.tool()
def atlas_metricas() -> dict:
    """Métricas de desempeño de las operaciones autónomas cerradas (paper o
    real): total, win rate, profit factor, avg win/loss, y progreso hacia los
    criterios del modo 'transicion' (200 ops, WR>52%, PF>1.0 — ver
    config.yaml: sistema.modo_actual)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchall()
    pnls      = [float(r[0]) for r in rows]
    total     = len(pnls)
    wins      = sum(1 for p in pnls if p > 0)
    losses    = total - wins
    ganancias = sum(p for p in pnls if p > 0)
    perdidas  = sum(-p for p in pnls if p < 0)
    wr  = (wins / total * 100) if total else 0.0
    pf  = (ganancias / perdidas) if perdidas > 0 else None
    avg_win  = (ganancias / wins) if wins else 0.0
    avg_loss = (perdidas / losses) if losses else 0.0
    return {
        "operaciones_cerradas": total,
        "wins":            wins,
        "losses":          losses,
        "win_rate_pct":    round(wr, 1),
        "profit_factor":   round(pf, 2) if pf is not None else None,
        "avg_win_usd":     round(avg_win, 2),
        "avg_loss_usd":    round(avg_loss, 2),
        "ratio_loss_win":  round(avg_loss / avg_win, 2) if avg_win else None,
        "progreso_transicion": (
            f"{total}/200 ops · WR {wr:.1f}% (req >52%) · "
            f"PF {pf:.2f} (req >1.0)" if pf is not None else f"{total}/200 ops"
        ),
    }


@mcp.tool()
def atlas_trades_abiertos() -> list[dict]:
    """Operaciones actualmente abiertas (en curso) en la cuenta. Lista vacía
    si no hay ninguna posición abierta en este momento."""
    abiertos = obtener_trades_autonomos_abiertos()
    return [
        {
            "id":             t[0],
            "direccion":      t[1],
            "precio_entrada": t[2],
            "stop":           t[3],
            "take":           t[4],
            "estrategia":     t[5],
        }
        for t in abiertos
    ]


@mcp.tool()
def atlas_trades_recientes(n: int = 10) -> list[dict]:
    """Últimas N operaciones autónomas cerradas, con motivo y resultado de
    cierre. Útil para revisar el historial reciente y detectar patrones
    (p. ej. cuántas se cierran por LOSS vs por señales inteligentes)."""
    n = max(1, min(n, 100))
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, fecha_cierre, direccion, precio_entrada, precio_salida, "
            "motivo_cierre, pnl, estrategia_principal "
            "FROM trades WHERE autonoma=1 AND pnl IS NOT NULL "
            "ORDER BY id DESC LIMIT ?",
            (n,),
        ).fetchall()
    return [
        {
            "id":           r[0],
            "fecha_cierre": r[1],
            "direccion":    r[2],
            "entrada":      r[3],
            "salida":       r[4],
            "motivo":       r[5],
            "pnl":          r[6],
            "estrategia":   r[7],
        }
        for r in rows
    ]


@mcp.tool()
def atlas_actividad_reciente(n: int = 15) -> list[dict]:
    """Últimos N eventos del log de actividad de ATLAS (cierres de trades,
    alertas, reentrenamientos, advertencias). Útil para diagnosticar qué ha
    estado pasando sin tener que leer storage/atlas.log directamente."""
    n = max(1, min(n, 100))
    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, tipo, agente, mensaje FROM activity_log "
            "ORDER BY id DESC LIMIT ?",
            (n,),
        ).fetchall()
    return [
        {"timestamp": r[0], "tipo": r[1], "agente": r[2], "mensaje": r[3]}
        for r in rows
    ]


if __name__ == "__main__":
    mcp.run(transport="stdio")
