"""Auditoría de edge continua — corre tras CADA cierre de trade.

Responde con honestidad "¿el motor tiene ya un edge medible?" en lugar de dejar
que una media cruda (que un solo windfall vuelve positiva) mienta. Misma
metodología que la auditoría manual del 2026-07-15
(ver [[project_op76_dejar_correr_ganadores]]): IC95% bootstrap de la media +
sensibilidad a quitar el mayor trade. Es la FUENTE ÚNICA de verdad: la Escuela
muestra al alumno exactamente este mismo cálculo.

- Persiste una fila por cierre en `edge_auditoria` (serie temporal del veredicto).
- Alerta por Telegram SOLO cuando la CATEGORÍA del veredicto cambia (no spamea).
- Nunca puede romper un cierre: el hook en `cerrar_trade_autonomo` va en try/except.
"""

import logging
import random
from datetime import UTC, datetime

from data.db import connect

logger = logging.getLogger("ATLAS")

N_MIN = 10  # muestra mínima para emitir veredicto (igual que la Escuela)


def _ic95_media_boot(valores: list[float], B: int = 3000) -> tuple[float, float]:
    """IC95% bootstrap (percentil) de la media. Determinista (seed fija) para que
    el mismo estado de la DB produzca siempre el mismo veredicto."""
    k = len(valores)
    if k < 2:
        return (0.0, 0.0)
    rng = random.Random(1234)
    medias = [sum(valores[rng.randrange(k)] for _ in range(k)) / k for _ in range(B)]
    medias.sort()
    return medias[int(0.025 * B)], medias[int(0.975 * B)]


def auditar_edge() -> dict | None:
    """Audita el edge del motor sobre TODOS los trades cerrados. Devuelve dict con
    n, wr, media, IC95%, media_sin_mayor, cobertura de slippage y veredicto — o
    None si no hay trades. Veredictos:
      SIN_MUESTRA — < N_MIN trades: no se decide.
      NEGATIVO    — IC95% de la media enteramente < 0 (el motor pierde).
      EDGE        — IC95% excluye el cero por arriba Y sobrevive a quitar el mayor
                    trade (señal rara, a mirar con lupa).
      SIN_EDGE    — el resto: el IC cruza el cero o todo depende de un windfall →
                    break-even, sin edge medible.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl, slippage_pts FROM trades "
            "WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchall()
    if not rows:
        return None
    pnls = [float(r[0]) for r in rows]
    n = len(pnls)
    wr = sum(1 for p in pnls if p > 0) / n
    media = sum(pnls) / n
    slip_cobertura = sum(1 for r in rows if r[1] is not None) / n
    base = {"n": n, "wr": wr, "media": media, "slip_cobertura": slip_cobertura}
    if n < N_MIN:
        return {
            **base,
            "ci_lo": 0.0,
            "ci_hi": 0.0,
            "media_sin_mayor": media,
            "veredicto": "SIN_MUESTRA",
        }
    lo, hi = _ic95_media_boot(pnls)
    media_sin_mayor = (sum(pnls) - max(pnls)) / (n - 1)
    if hi < 0:
        veredicto = "NEGATIVO"
    elif lo > 0 and media_sin_mayor > 0:
        veredicto = "EDGE"
    else:
        veredicto = "SIN_EDGE"
    return {
        **base,
        "ci_lo": lo,
        "ci_hi": hi,
        "media_sin_mayor": media_sin_mayor,
        "veredicto": veredicto,
    }


def _asegurar_tabla(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS edge_auditoria ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc TEXT NOT NULL, "
        "n INTEGER, wr REAL, media REAL, ci_lo REAL, ci_hi REAL, "
        "media_sin_mayor REAL, veredicto TEXT)"
    )


def registrar_auditoria_tras_cierre() -> dict | None:
    """Hook por-cierre: audita, persiste una fila, loguea una línea y alerta por
    Telegram solo si la CATEGORÍA del veredicto cambió. Robusto: no debe romper
    el cierre (el llamador además lo envuelve en try/except)."""
    a = auditar_edge()
    if a is None:
        return None
    with connect() as conn:
        _asegurar_tabla(conn)
        prev = conn.execute(
            "SELECT veredicto FROM edge_auditoria ORDER BY id DESC LIMIT 1"
        ).fetchone()
        previo = prev[0] if prev else None
        conn.execute(
            "INSERT INTO edge_auditoria "
            "(ts_utc, n, wr, media, ci_lo, ci_hi, media_sin_mayor, veredicto) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(UTC).isoformat(),
                a["n"],
                a["wr"],
                a["media"],
                a["ci_lo"],
                a["ci_hi"],
                a["media_sin_mayor"],
                a["veredicto"],
            ),
        )
    logger.info(
        "Auditoria edge: %s | N=%d WR=%.0f%% media=%+.0f IC95=[%+.0f,%+.0f] "
        "sin_mayor=%+.0f slip=%.0f%%",
        a["veredicto"],
        a["n"],
        a["wr"] * 100,
        a["media"],
        a["ci_lo"],
        a["ci_hi"],
        a["media_sin_mayor"],
        a["slip_cobertura"] * 100,
    )
    if previo and previo != a["veredicto"] and a["veredicto"] != "SIN_MUESTRA":
        try:
            from core.telegram_notifier import send_telegram

            send_telegram(
                f"🔎 <b>Auditoria de edge: {previo} → {a['veredicto']}</b>\n"
                f"N={a['n']} · WR {a['wr']:.0%} · media {a['media']:+.0f}$/op\n"
                f"IC95% [{a['ci_lo']:+.0f}, {a['ci_hi']:+.0f}] · sin el mayor "
                f"{a['media_sin_mayor']:+.0f}$/op"
            )
        except Exception as exc:
            logger.warning("auditoria_edge: no se pudo alertar el cambio: %s", exc)
    return a


if __name__ == "__main__":
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    a = auditar_edge()
    if not a:
        print("Sin trades cerrados aún.")
    else:
        print(f"Veredicto: {a['veredicto']}")
        print(f"  N={a['n']} · WR {a['wr']:.0%} · media {a['media']:+.1f}$/op")
        print(f"  IC95% de la media: [{a['ci_lo']:+.1f}, {a['ci_hi']:+.1f}]$/op")
        print(f"  media sin el mayor trade: {a['media_sin_mayor']:+.1f}$/op")
        print(f"  cobertura de slippage: {a['slip_cobertura']:.0%} de los trades")
