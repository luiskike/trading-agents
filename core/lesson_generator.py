"""Generador de lección diaria y perfil de trader."""
import sys
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import defaultdict
sys.path.insert(0, str(Path(__file__).parent.parent))

from data.db import (
    connect, crear_tablas,
    guardar_daily_lesson, guardar_trader_profile,
)


def _hoy_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _ayer_utc() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")


def _trades_hoy(autonomas: bool | None = None, fecha: str | None = None) -> list:
    fecha = fecha or _hoy_utc()
    with connect() as conn:
        if autonomas is True:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                "precio_salida, pnl, motivo_cierre, estrategia_principal, contexto_mercado "
                "FROM trades WHERE autonoma=1 AND fecha_apertura LIKE ? "
                "AND fecha_cierre IS NOT NULL",
                (fecha + "%",)
            ).fetchall()
        elif autonomas is False:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                "precio_salida, pnl, motivo_cierre, estrategia_principal, contexto_mercado "
                "FROM trades WHERE (autonoma IS NULL OR autonoma=0) "
                "AND (simulado IS NULL OR simulado=0) "
                "AND fecha_apertura LIKE ? AND fecha_cierre IS NOT NULL",
                (fecha + "%",)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                "precio_salida, pnl, motivo_cierre, estrategia_principal, contexto_mercado "
                "FROM trades WHERE fecha_apertura LIKE ? AND fecha_cierre IS NOT NULL",
                (fecha + "%",)
            ).fetchall()
    return rows


def _activity_hoy(fecha: str | None = None) -> list:
    fecha = fecha or _hoy_utc()
    with connect() as conn:
        return conn.execute(
            "SELECT timestamp, tipo, agente, mensaje FROM activity_log "
            "WHERE timestamp LIKE ? ORDER BY timestamp ASC",
            (fecha + "%",)
        ).fetchall()


def _detectar_regimen(trades: list) -> str:
    """Infiere el régimen de mercado del día por el patrón de señales."""
    if not trades:
        return "sin datos"
    buys  = sum(1 for t in trades if t[3] == "BUY")
    sells = sum(1 for t in trades if t[3] == "SELL")
    total = len(trades)
    if total == 0:
        return "sin datos"
    if buys / total > 0.7:
        return "tendencia alcista"
    if sells / total > 0.7:
        return "tendencia bajista"
    if total >= 4:
        return "rango / volátil"
    return "mixto"


def _mejor_peor(trades: list) -> tuple:
    if not trades:
        return None, None
    by_pnl = sorted(trades, key=lambda t: float(t[6] or 0))
    return by_pnl[-1], by_pnl[0]


def _estrategia_dominante(trades: list) -> str:
    conteo: dict = defaultdict(int)
    for t in trades:
        est = t[8] or "desconocida"
        conteo[est] += 1
    if not conteo:
        return "ninguna"
    return max(conteo, key=conteo.__getitem__)


def _detectar_patron_horario(dias: int = 20) -> str:
    """Busca si hay un horario consistente de buen rendimiento en los últimos N días."""
    since = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%d")
    with connect() as conn:
        rows = conn.execute(
            "SELECT fecha_apertura, pnl FROM trades "
            "WHERE fecha_apertura >= ? AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL",
            (since,)
        ).fetchall()

    if len(rows) < 10:
        return ""

    hora_pnl: dict = defaultdict(list)
    for fecha_ap, pnl in rows:
        try:
            hora = int(str(fecha_ap)[11:13])
            hora_pnl[hora].append(float(pnl or 0))
        except Exception:
            pass

    if not hora_pnl:
        return ""

    mejor_hora = max(hora_pnl, key=lambda h: sum(hora_pnl[h]))
    pnl_mejor  = sum(hora_pnl[mejor_hora])
    n_dias     = len(hora_pnl[mejor_hora])

    if pnl_mejor > 0 and n_dias >= 3:
        return (f"Los últimos {dias} días el mejor rendimiento fue "
                f"alrededor de las {mejor_hora:02d}:00 UTC "
                f"(${pnl_mejor:+.0f} en {n_dias} sesiones).")
    return ""


def generate_daily_lesson(fecha: str | None = None) -> dict:
    """Genera la lección del día (o de `fecha`, YYYY-MM-DD) y la guarda en SQLite."""
    crear_tablas()
    hoy      = fecha or _hoy_utc()
    trades   = _trades_hoy(fecha=hoy)
    actividad = _activity_hoy(fecha=hoy)

    regimen    = _detectar_regimen(trades)
    estrategia = _estrategia_dominante(trades)
    mejor, peor = _mejor_peor(trades)
    patron     = _detectar_patron_horario()

    mejor_id = int(mejor[0]) if mejor else None
    peor_id  = int(peor[0])  if peor  else None

    # Resumen de la mejor operación
    def _fmt_trade(t):
        if not t:
            return "Sin operación"
        return (f"#{t[0]} | {t[3]} | Entrada {float(t[4]):,.2f} → "
                f"Salida {float(t[5] or t[4]):,.2f} | PnL ${float(t[6] or 0):+.2f} | "
                f"Estrategia: {t[8] or '—'}")

    # Tarea para mañana
    if peor and peor[8]:
        tarea = (f"Observa con atención las condiciones de mercado antes de "
                 f"seguir señales de '{peor[8]}'. "
                 f"¿El mercado tenía tendencia o estaba en rango?")
    elif not trades:
        tarea = "Observa las primeras 2 velas del día (9:30-10:30 ET) y anota si el NQ tiende o rangea."
    else:
        tarea = f"Estudia el régimen '{regimen}' de hoy y cómo respondieron las estrategias."

    contenido = {
        "trades_hoy":      len(trades),
        "regimen":         regimen,
        "estrategia":      estrategia,
        "mejor_trade":     _fmt_trade(mejor),
        "peor_trade":      _fmt_trade(peor),
        "patron_horario":  patron,
        "actividad_count": len(actividad),
    }

    guardar_daily_lesson(
        fecha=hoy,
        regimen=regimen,
        estrategia=estrategia,
        mejor_op_id=mejor_id,
        peor_op_id=peor_id,
        patron=patron,
        tarea=tarea,
        contenido=contenido,
    )
    print(f"[LessonGenerator] Lección del {hoy} generada. Trades: {len(trades)}, "
          f"Régimen: {regimen}.")
    return contenido


def analyze_trader_profile() -> dict:
    """Analiza todas las operaciones cerradas (manuales y autónomas) y guarda el perfil en SQLite."""
    crear_tablas()
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
            "precio_salida, pnl, motivo_cierre, estrategia_principal, stop, take "
            "FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_apertura ASC"
        ).fetchall()

    total = len(rows)
    if total == 0:
        guardar_trader_profile(0, 0.0, [], [], "—", "—")
        return {"total_ops": 0}

    pnls    = [float(r[6] or 0) for r in rows]
    wins    = sum(1 for p in pnls if p > 0)
    win_rate = wins / total * 100

    fortalezas = []
    mejoras    = []

    # ── Análisis de stops ────────────────────────────────────────────────
    stops_respetados = sum(
        1 for r in rows
        if r[7] in ("Stop", "LOSS") or (float(r[6] or 0) < 0)
    )
    if total > 0 and stops_respetados / total >= 0.9:
        fortalezas.append("✅ Respetas los stops — evitas pérdidas catastróficas")

    # ── Análisis de horario ───────────────────────────────────────────────
    horas = []
    for r in rows:
        try:
            horas.append(int(str(r[1])[11:13]))
        except Exception:
            pass
    almuerzo = sum(1 for h in horas if 12 <= h <= 13)
    if total > 5 and almuerzo / total < 0.1:
        fortalezas.append("✅ Evitas el horario de baja liquidez (mediodía NY)")

    # ── Win rate por estrategia ───────────────────────────────────────────
    est_stats: dict = defaultdict(lambda: {"ops": 0, "wins": 0})
    for r in rows:
        est = r[8] or "manual"
        est_stats[est]["ops"]  += 1
        if float(r[6] or 0) > 0:
            est_stats[est]["wins"] += 1

    mejor_est = max(
        est_stats.items(),
        key=lambda kv: kv[1]["wins"] / kv[1]["ops"] if kv[1]["ops"] > 0 else 0,
        default=(None, {"ops": 0, "wins": 0})
    )
    for est, d in est_stats.items():
        if d["ops"] >= 3:
            wr = d["wins"] / d["ops"] * 100
            if wr < 35:
                mejoras.append(f"⚠️ Win rate bajo en {est} ({wr:.0f}%) — revisa condiciones de entrada")
            elif wr > 55:
                fortalezas.append(f"✅ Buen rendimiento con {est} ({wr:.0f}% win rate)")

    # ── Sesgo emocional en rachas ganadoras ──────────────────────────────
    racha_win = racha_actual = 0
    ops_post_racha = 0
    for i, r in enumerate(rows):
        if float(r[6] or 0) > 0:
            racha_actual += 1
            racha_win = max(racha_win, racha_actual)
        else:
            if racha_actual >= 2 and i + 1 < len(rows):
                ops_post_racha += 1
            racha_actual = 0

    if ops_post_racha >= 3:
        mejoras.append("⚠️ Posible sesgo emocional — operas más después de rachas ganadoras")

    # ── Estrategia y horario recomendados ─────────────────────────────────
    est_rec = mejor_est[0] if mejor_est[0] else "VWAP"
    hora_rec = "09:30 – 11:30 ET"
    if horas:
        hora_moda = max(set(horas), key=horas.count)
        pnl_por_hora = defaultdict(float)
        for r, h in zip(rows, horas):
            pnl_por_hora[h] += float(r[6] or 0)
        mejor_hora_pnl = max(pnl_por_hora, key=pnl_por_hora.__getitem__, default=9)
        hora_rec = f"{mejor_hora_pnl:02d}:00 – {mejor_hora_pnl+2:02d}:00 UTC"

    if not fortalezas:
        fortalezas.append("🔍 Aún no hay suficiente historial para detectar fortalezas claras")
    if not mejoras:
        mejoras.append("🔍 Sin áreas de mejora detectadas — ¡sigue así!")

    guardar_trader_profile(
        total_ops=total,
        win_rate=round(win_rate, 2),
        fortalezas=fortalezas,
        mejoras=mejoras,
        estrategia_rec=est_rec,
        horario_rec=hora_rec,
    )
    print(f"[TraderProfile] Analizado. {total} ops, WR: {win_rate:.1f}%, "
          f"Est. recomendada: {est_rec}.")
    return {
        "total_ops": total, "win_rate": win_rate,
        "fortalezas": fortalezas, "mejoras": mejoras,
        "estrategia_rec": est_rec, "horario_rec": hora_rec,
    }


if __name__ == "__main__":
    print("=== Generando lección del día ===")
    lesson = generate_daily_lesson()
    print(json.dumps(lesson, indent=2, ensure_ascii=False))

    print("\n=== Analizando perfil de trader ===")
    profile = analyze_trader_profile()
    print(json.dumps(profile, indent=2, ensure_ascii=False))
