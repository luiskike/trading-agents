"""Motor de replay — reproduce operaciones pasadas vela a vela."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from data.db import connect


def _trade_info(trade_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
            "precio_salida, pnl, motivo_cierre, estrategia_principal, stop, take "
            "FROM trades WHERE id=?",
            (trade_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "apertura": row[1],
        "cierre": row[2],
        "direccion": row[3],
        "entrada": row[4],
        "salida": row[5],
        "pnl": row[6],
        "motivo": row[7],
        "estrategia": row[8],
        "stop": row[9],
        "take": row[10],
    }


def _velas_periodo(ts_inicio: str, ts_fin: str | None) -> list[dict]:
    """Devuelve velas de market_data entre las dos fechas."""
    with connect() as conn:
        if ts_fin:
            rows = conn.execute(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM market_data WHERE timestamp >= ? AND timestamp <= ? "
                "ORDER BY timestamp ASC LIMIT 200",
                (ts_inicio[:19], ts_fin[:19]),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM market_data WHERE timestamp >= ? "
                "ORDER BY timestamp ASC LIMIT 50",
                (ts_inicio[:19],),
            ).fetchall()
    return [
        {"ts": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
        for r in rows
    ]


def _outputs_agentes_periodo(ts_inicio: str, ts_fin: str | None) -> list[dict]:
    """Devuelve outputs de agent_outputs en el período."""
    with connect() as conn:
        if ts_fin:
            rows = conn.execute(
                "SELECT timestamp, agent_name, output_json, confidence "
                "FROM agent_outputs WHERE timestamp >= ? AND timestamp <= ? "
                "ORDER BY timestamp ASC LIMIT 200",
                (ts_inicio[:19], ts_fin[:19]),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT timestamp, agent_name, output_json, confidence "
                "FROM agent_outputs WHERE timestamp >= ? "
                "ORDER BY timestamp ASC LIMIT 50",
                (ts_inicio[:19],),
            ).fetchall()
    frames = []
    for ts, nombre, output_str, conf in rows:
        try:
            output = json.loads(output_str)
        except Exception:
            output = {}
        frames.append(
            {
                "ts": ts,
                "agente": nombre,
                "output": output,
                "confianza": conf,
            }
        )
    return frames


def replay_trade(trade_id: int) -> dict:
    """
    Carga una operación y las velas + outputs de agentes de su período.
    Retorna un dict listo para reproducir frame a frame en la UI.
    """
    trade = _trade_info(trade_id)
    if not trade:
        return {"error": f"No se encontró la operación #{trade_id}"}

    ts_inicio = trade["apertura"] or ""
    ts_fin = trade["cierre"]

    velas = _velas_periodo(ts_inicio, ts_fin)
    outputs = _outputs_agentes_periodo(ts_inicio, ts_fin)

    # Combinar: por cada vela, adjuntar outputs de agentes en ese instante
    frames = []
    for vela in velas:
        ts_v = vela["ts"][:16]  # "2026-05-25 10:32"
        outputs_vela = [o for o in outputs if o["ts"][:16] == ts_v]

        # PnL flotante en este momento
        precio = vela["close"]
        if trade["entrada"] and precio:
            if trade["direccion"] == "BUY":
                pnl_float = (float(precio) - float(trade["entrada"])) * 2.0
            else:
                pnl_float = (float(trade["entrada"]) - float(precio)) * 2.0
        else:
            pnl_float = 0.0

        frames.append(
            {
                "vela": vela,
                "outputs": outputs_vela,
                "pnl_flotante": round(pnl_float, 2),
            }
        )

    return {
        "trade": trade,
        "frames": frames,
        "total_frames": len(frames),
        "total_outputs": len(outputs),
    }


def listar_trades_con_replay(n: int = 30) -> list[dict]:
    """Lista operaciones que tienen velas en market_data para poder reproducir."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, fecha_apertura, fecha_cierre, direccion, pnl, "
            "motivo_cierre, estrategia_principal, autonoma "
            "FROM trades WHERE fecha_cierre IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT ?",
            (n,),
        ).fetchall()
    result = []
    for r in rows:
        result.append(
            {
                "id": r[0],
                "apertura": r[1],
                "cierre": r[2],
                "dir": r[3],
                "pnl": r[4],
                "motivo": r[5],
                "estrategia": r[6],
                "autonoma": bool(r[7]),
            }
        )
    return result


if __name__ == "__main__":
    trades = listar_trades_con_replay(5)
    if trades:
        tid = trades[0]["id"]
        print(f"Reproduciendo operación #{tid}...")
        replay = replay_trade(tid)
        print(f"Frames: {replay['total_frames']} | Outputs: {replay['total_outputs']}")
        if replay["frames"]:
            print("Primer frame:", replay["frames"][0])
    else:
        print("No hay operaciones cerradas para reproducir.")
