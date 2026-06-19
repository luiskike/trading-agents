"""Generador de reportes de estado del proyecto ATLAS."""

import json
import logging
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))

from data.db import PNL_NORMALIZADO_SQL, connect

logger = logging.getLogger("ATLAS")

REPORTS_DIR = Path(__file__).parent.parent / "storage" / "reports"
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
PROJECT_START = datetime(2025, 1, 1, tzinfo=UTC)  # ajustar si se sabe fecha real

SEP = "=" * 55
SEP2 = "-" * 55


def _now() -> datetime:
    return datetime.now(UTC)


def _semana_desde_inicio() -> int:
    delta = (_now() - PROJECT_START).days
    return max(1, delta // 7 + 1)


def _fmt(val, fmt=".2f", prefix=""):
    try:
        return f"{prefix}{val:{fmt}}"
    except Exception:
        return str(val)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers de datos
# ─────────────────────────────────────────────────────────────────────────────


def _trades_periodo(
    dias: int | None = 7, autonomas: bool | None = None, manuales: bool = False
) -> list:
    with connect() as conn:
        since = (_now() - timedelta(days=dias)).isoformat() if dias else "2000-01-01"
        if autonomas is True:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                f"precio_salida, {PNL_NORMALIZADO_SQL}, motivo_cierre, "
                "estrategia_principal, stop, take "
                "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                "AND fecha_apertura >= ? AND pnl IS NOT NULL ORDER BY fecha_apertura",
                (since,),
            ).fetchall()
        elif manuales:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                "precio_salida, pnl, motivo_cierre, estrategia_principal, stop, take, "
                "COALESCE(notas,'') "
                "FROM trades WHERE (autonoma IS NULL OR autonoma=0) "
                "AND fecha_cierre IS NOT NULL AND fecha_apertura >= ? "
                "AND pnl IS NOT NULL ORDER BY fecha_apertura",
                (since,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, fecha_apertura, fecha_cierre, direccion, precio_entrada, "
                f"precio_salida, {PNL_NORMALIZADO_SQL}, motivo_cierre, "
                "estrategia_principal, stop, take "
                "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                "AND pnl IS NOT NULL ORDER BY fecha_apertura"
            ).fetchall()
    return rows


def _metricas(trades: list) -> dict:
    if not trades:
        return {
            "total": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "pf": 0.0,
            "pnl": 0.0,
            "max_dd": 0.0,
            "mejor": None,
            "peor": None,
            "racha_win": 0,
            "racha_loss": 0,
        }
    pnls = [float(t[6] or 0) for t in trades]
    total = len(pnls)
    wins = sum(1 for p in pnls if p > 0)
    losses = total - wins
    sum_w = sum(p for p in pnls if p > 0)
    sum_l = abs(sum(p for p in pnls if p < 0))
    pf = (sum_w / sum_l) if sum_l > 0 else float("inf")
    pnl = sum(pnls)

    # Drawdown
    cum = peak = max_dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)

    # Rachas
    max_win = max_loss = cur = 0
    for p in pnls:
        if p > 0:
            cur = cur + 1 if cur > 0 else 1
            max_win = max(max_win, cur)
        else:
            cur = cur - 1 if cur < 0 else -1
            max_loss = max(max_loss, abs(cur))

    mejor_idx = pnls.index(max(pnls))
    peor_idx = pnls.index(min(pnls))

    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "win_rate": wins / total * 100 if total > 0 else 0.0,
        "pf": pf,
        "pnl": pnl,
        "max_dd": max_dd,
        "mejor": trades[mejor_idx],
        "peor": trades[peor_idx],
        "racha_win": max_win,
        "racha_loss": max_loss,
    }


def _hora_mejor_peor(trades: list) -> tuple[str, str]:
    hora_wins = defaultdict(int)
    hora_total = defaultdict(int)
    for t in trades:
        try:
            h = int(str(t[1])[11:13])
            hora_total[h] += 1
            if float(t[6] or 0) > 0:
                hora_wins[h] += 1
        except Exception:
            pass
    if not hora_total:
        return "—", "—"
    wr_por_hora = {h: hora_wins[h] / hora_total[h] * 100 for h in hora_total}
    mejor_h = max(wr_por_hora, key=wr_por_hora.__getitem__)
    peor_h = min(wr_por_hora, key=wr_por_hora.__getitem__)
    return (
        f"{mejor_h:02d}:xx UTC ({wr_por_hora[mejor_h]:.0f}% WR)",
        f"{peor_h:02d}:xx UTC ({wr_por_hora[peor_h]:.0f}% WR)",
    )


def _semanas_historico() -> list[dict]:
    """Agrupa todas las ops autónomas por semanas ISO."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT fecha_apertura, pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_apertura"
        ).fetchall()
    semanas: dict = defaultdict(list)
    for fecha_ap, pnl in rows:
        try:
            dt = datetime.fromisoformat(str(fecha_ap)[:19])
            clave = dt.strftime("%Y-W%W")
            semanas[clave].append(float(pnl or 0))
        except Exception:
            pass
    result = []
    for clave in sorted(semanas):
        pnls = semanas[clave]
        wins = sum(1 for p in pnls if p > 0)
        total = len(pnls)
        sum_w = sum(p for p in pnls if p > 0)
        sum_l = abs(sum(p for p in pnls if p < 0))
        result.append(
            {
                "semana": clave,
                "ops": total,
                "wins": wins,
                "wr": wins / total * 100 if total > 0 else 0.0,
                "pf": (sum_w / sum_l) if sum_l > 0 else float("inf"),
                "pnl": sum(pnls),
            }
        )
    return result


def _tendencia_4semanas(semanas: list[dict]) -> str:
    if len(semanas) < 2:
        return "INSUFICIENTES DATOS"
    ultimas = semanas[-4:]
    wrs = [s["wr"] for s in ultimas]
    if len(wrs) >= 3:
        if all(wrs[i] < wrs[i + 1] for i in range(len(wrs) - 1)):
            return "MEJORANDO"
        if all(wrs[i] > wrs[i + 1] for i in range(len(wrs) - 1)):
            return "EMPEORANDO"
        spread = max(wrs) - min(wrs)
        if spread < 2.0:
            return "ESTANCADO"
    return "VARIABLE"


def _model_info() -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT ruta_archivo, fecha_entrenamiento, metricas_json "
            "FROM model_versions WHERE activo=1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return {}
    metricas = {}
    try:
        metricas = json.loads(row[2]) if row[2] else {}
    except Exception:
        pass
    return {
        "ruta": row[0],
        "fecha": row[1],
        "accuracy": metricas.get("accuracy_test", None),
    }


def _model_performances() -> list:
    with connect() as conn:
        return conn.execute(
            "SELECT timestamp, mejoro FROM model_performance ORDER BY id"
        ).fetchall()


def _activity_semana() -> tuple[int, int, int]:
    since = (_now() - timedelta(days=7)).isoformat()
    with connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM activity_log WHERE timestamp >= ?", (since,)
        ).fetchone()[0]
        errores = conn.execute(
            "SELECT COUNT(*) FROM activity_log WHERE tipo='ERROR' AND timestamp >= ?", (since,)
        ).fetchone()[0]
        ciclos = conn.execute(
            "SELECT COUNT(*) FROM activity_log WHERE tipo='CICLO' AND timestamp >= ?", (since,)
        ).fetchone()[0]
    return total, errores, ciclos


def _velas_semana() -> tuple[int, int]:
    since = (_now() - timedelta(days=7)).isoformat()
    with connect() as conn:
        velas = conn.execute(
            "SELECT COUNT(*) FROM market_data WHERE timestamp >= ?", (since,)
        ).fetchone()[0]
    horas_mercado = 5 * 6.5  # 5 días * 6.5 h RTH
    esperadas = int(horas_mercado * 60)  # minutos
    return velas, esperadas


def _signals_semana() -> dict:
    since = (_now() - timedelta(days=7)).isoformat()
    with connect() as conn:
        rows = conn.execute(
            "SELECT output_json FROM agent_outputs "
            "WHERE agent_name='SignalAgent' AND timestamp >= ?",
            (since,),
        ).fetchall()
    buy = sell = hold = 0
    for (raw,) in rows:
        try:
            d = json.loads(raw)
            s = d.get("senal", "HOLD")
            if s == "BUY":
                buy += 1
            elif s == "SELL":
                sell += 1
            else:
                hold += 1
        except Exception:
            pass
    return {"buy": buy, "sell": sell, "hold": hold, "total": buy + sell + hold}


def _regimen_dominante() -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT output_json FROM agent_outputs "
            "WHERE agent_name='RegimeAgent' ORDER BY timestamp DESC LIMIT 100"
        ).fetchall()
    conteo: dict = defaultdict(int)
    for (raw,) in row:
        try:
            conteo[json.loads(raw).get("regimen", "?")] += 1
        except Exception:
            pass
    if not conteo:
        return "Sin datos"
    return max(conteo, key=conteo.__getitem__)


def _criterios_nivel1(m_hist: dict, semanas: list, errores: int) -> list[tuple]:
    n_ops = m_hist.get("total", 0)
    wr30 = _metricas(_trades_periodo(30, autonomas=True)).get("win_rate", 0)
    pf30 = _metricas(_trades_periodo(30, autonomas=True)).get("pf", 0)
    dd_max = m_hist.get("max_dd", 0)
    semanas_activas = len(semanas)

    criterios = [
        ("200+ operaciones autónomas", n_ops >= 200, n_ops >= 100, f"{n_ops} ops"),
        ("Win rate > 52% (30d)", wr30 >= 52, wr30 >= 48, f"{wr30:.1f}%"),
        ("Profit factor > 1.3 (30d)", pf30 >= 1.3, pf30 >= 1.1, f"{pf30:.2f}"),
        ("Drawdown máx < 5%", dd_max < 500, dd_max < 750, f"${dd_max:.0f}"),
        (
            "4+ semanas continuas",
            semanas_activas >= 4,
            semanas_activas >= 2,
            f"{semanas_activas} semanas",
        ),
        ("Sin errores críticos", errores < 5, errores < 20, f"{errores} errores"),
    ]
    return criterios


def _criterios_nivel2(m_hist: dict, semanas: list) -> list[tuple]:
    n_ops = m_hist.get("total", 0)
    wr60 = _metricas(_trades_periodo(60, autonomas=True)).get("win_rate", 0)
    pf60 = _metricas(_trades_periodo(60, autonomas=True)).get("pf", 0)
    dd_max = m_hist.get("max_dd", 0)
    semanas_act = len(semanas)
    man = _metricas(_trades_periodo(28, manuales=True))
    pnl_semanas_neg = sum(1 for s in semanas[-4:] if s["pnl"] < 0) if len(semanas) >= 4 else "N/A"

    criterios = [
        ("500+ operaciones autónomas", n_ops >= 500, n_ops >= 250, f"{n_ops} ops"),
        ("Win rate > 55% (60d)", wr60 >= 55, wr60 >= 50, f"{wr60:.1f}%"),
        ("Profit factor > 1.5 (60d)", pf60 >= 1.5, pf60 >= 1.2, f"{pf60:.2f}"),
        ("Drawdown máx < 3%", dd_max < 300, dd_max < 500, f"${dd_max:.0f}"),
        ("8+ semanas en demo manual", semanas_act >= 8, semanas_act >= 4, f"{semanas_act} semanas"),
        (
            "Win rate personal > 50% (4sem)",
            man.get("win_rate", 0) >= 50,
            man.get("win_rate", 0) >= 40,
            f"{man.get('win_rate', 0):.1f}%",
        ),
        (
            "Sin semanas PnL negativo (4sem)",
            pnl_semanas_neg == 0,
            pnl_semanas_neg in (0, 1),
            f"{pnl_semanas_neg} semanas neg.",
        ),
    ]
    return criterios


def _veredicto(criterios: list[tuple]) -> str:
    cumplidos = sum(1 for _, ok, _, _ in criterios if ok)
    total = len(criterios)
    if cumplidos == total:
        return "LISTO"
    if cumplidos >= total * 0.7:
        return "CASI LISTO"
    return "NO LISTO"


def _render_criterios(criterios: list[tuple]) -> str:
    lines = []
    for nombre, ok, parcial, actual in criterios:
        if ok:
            icono = "[OK]"
        elif parcial:
            icono = "[~~]"
        else:
            icono = "[ ]"
        lines.append(f"  {icono} {nombre}")
        lines.append(f"       Actual: {actual}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# ReportGenerator
# ─────────────────────────────────────────────────────────────────────────────


class ReportGenerator:
    def _build_report(self, tipo: str = "SEMANAL", dias: int = 7) -> str:
        ahora = _now()
        inicio = ahora - timedelta(days=dias)
        semana_n = _semana_desde_inicio()

        lines = []
        a = lines.append

        # ── ENCABEZADO ────────────────────────────────────────────────────────
        a(SEP)
        a("ATLAS — REPORTE DE ESTADO DEL PROYECTO")
        a(f"Tipo: {tipo}")
        a(f"Periodo: {inicio.strftime('%Y-%m-%d')} - {ahora.strftime('%Y-%m-%d')}")
        a(f"Semana #{semana_n} desde el inicio del proyecto")
        a(f"Generado: {ahora.strftime('%Y-%m-%d %H:%M UTC')}")
        a(SEP)

        # ── SECCIÓN 1 — SALUD DEL SISTEMA ────────────────────────────────────
        a("\nSECCION 1 — SALUD DEL SISTEMA")
        a(SEP2)

        total_act, errores, ciclos = _activity_semana()
        velas, esperadas = _velas_semana()
        completitud = min(velas / esperadas * 100, 100) if esperadas > 0 else 0

        ultima_act = None
        with connect() as conn:
            row = conn.execute(
                "SELECT timestamp FROM activity_log ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
            if row:
                ultima_act = row[0][:16]

        if completitud >= 95 and errores < 5:
            salud = "SALUDABLE"
        elif completitud >= 80 or errores < 20:
            salud = "DEGRADADO"
        else:
            salud = "CRITICO"

        a("\nMotor ATLAS:")
        a(f"  Estado:               {'ACTIVO' if ultima_act else 'INACTIVO'}")
        a(f"  Ultima actividad:     {ultima_act or 'Nunca'}")
        a(f"  Ciclos ejecutados:    {ciclos}")
        a(f"  Velas descargadas:    {velas}")
        a(f"  Velas esperadas RTH:  {esperadas}")
        a(f"  Completitud datos:    {completitud:.1f}%")
        a(f"  Errores registrados:  {errores}")

        model = _model_info()
        a("\nModelos:")
        if model:
            acc_str = f"{model['accuracy']:.1%}" if model.get("accuracy") else "N/A"
            a("  PredictionAgent:")
            a(f"    Archivo:  {Path(model['ruta']).name if model.get('ruta') else '—'}")
            a(f"    Entrenado: {(model.get('fecha') or '—')[:19]}")
            a(f"    Accuracy:  {acc_str}")
        else:
            a("  Sin modelo registrado en DB")

        perfs = _model_performances()
        if perfs:
            mejoras = sum(1 for _, m in perfs if m)
            a(f"\n  Reentrenamientos totales: {len(perfs)}")
            a(f"  Que mejoraron el modelo:  {mejoras} ({mejoras / len(perfs) * 100:.0f}%)")
        else:
            a("\n  Sin reentrenamientos registrados aun")

        a(f"\nEstado general del sistema: {salud}")

        # ── SECCIÓN 2 — DESEMPEÑO ATLAS ───────────────────────────────────────
        a("\n\nSECCION 2 — DESEMPENO DE ATLAS (paper trading)")
        a(SEP2)

        t7 = _trades_periodo(7, autonomas=True)
        t_all = _trades_periodo(None, autonomas=True)
        m7 = _metricas(t7)
        m_all = _metricas(t_all)

        def _fmt_trade_line(t):
            if not t:
                return "  N/A"
            return (
                f"  #{t[0]} | {str(t[1])[:16]} | {t[3]} | "
                f"PnL ${float(t[6] or 0):+.2f} | {t[8] or '—'}"
            )

        mejor_h, peor_h = _hora_mejor_peor(t7)

        pf7_str = f"{m7['pf']:.2f}" if m7["pf"] != float("inf") else "inf"
        pf_all_str = f"{m_all['pf']:.2f}" if m_all["pf"] != float("inf") else "inf"

        a("\nPeriodo semanal (ultimos 7 dias):")
        a(f"  Total operaciones:     {m7['total']}")
        a(f"  Ganadoras / Perdedoras: {m7['wins']} / {m7['losses']}")
        a(f"  Win rate:              {m7['win_rate']:.1f}%")
        a(f"  Profit factor:         {pf7_str}")
        a(f"  PnL:                   ${m7['pnl']:+.2f}")
        a(f"  Drawdown maximo:       ${m7['max_dd']:.2f}")
        a(f"  Racha ganadora max:    {m7['racha_win']}")
        a(f"  Racha perdedora max:   {m7['racha_loss']}")
        a("  Mejor operacion:")
        a(_fmt_trade_line(m7.get("mejor")))
        a("  Peor operacion:")
        a(_fmt_trade_line(m7.get("peor")))
        a(f"  Hora mejor win rate:   {mejor_h}")
        a(f"  Hora peor win rate:    {peor_h}")

        a("\nPeriodo total historico:")
        a(f"  Total operaciones:     {m_all['total']}")
        a(f"  Win rate historico:    {m_all['win_rate']:.1f}%")
        a(f"  Profit factor hist.:   {pf_all_str}")
        a(f"  PnL acumulado:         ${m_all['pnl']:+.2f}")
        a(f"  Drawdown maximo hist.: ${m_all['max_dd']:.2f}")

        semanas = _semanas_historico()
        if semanas:
            sem_mejor = max(semanas, key=lambda s: s["pnl"])
            sem_peor = min(semanas, key=lambda s: s["pnl"])
            a(f"  Mejor semana: {sem_mejor['semana']} (${sem_mejor['pnl']:+.2f})")
            a(f"  Peor semana:  {sem_peor['semana']} (${sem_peor['pnl']:+.2f})")

        tendencia = _tendencia_4semanas(semanas)
        a(f"\nTendencia (ultimas 4 semanas): {tendencia}")

        # ── SECCIÓN 3 — CALIDAD DE SEÑALES ───────────────────────────────────
        a("\n\nSECCION 3 — CALIDAD DE SENALES")
        a(SEP2)

        sigs = _signals_semana()
        a("\nEsta semana:")
        a(f"  Senales BUY:    {sigs['buy']}")
        a(f"  Senales SELL:   {sigs['sell']}")
        a(f"  Senales HOLD:   {sigs['hold']}")
        a(f"  Total ciclos:   {sigs['total']}")
        if sigs["total"] > 0 and m7["total"] > 0:
            conv = m7["total"] / max(sigs["buy"] + sigs["sell"], 1) * 100
            a(f"  Conversion a operaciones: {conv:.1f}%")

        regimen_dom = _regimen_dominante()
        a(f"\nRegimen de mercado dominante esta semana: {regimen_dom}")

        # Win rate por estrategia (de trades con estrategia_principal)
        a("\nRendimiento por estrategia (operaciones ATLAS esta semana):")
        est_data: dict = defaultdict(lambda: {"ops": 0, "wins": 0})
        for t in t7:
            est = t[8] or "desconocida"
            est_data[est]["ops"] += 1
            if float(t[6] or 0) > 0:
                est_data[est]["wins"] += 1
        if est_data:
            for nombre, d in sorted(est_data.items()):
                wr = d["wins"] / d["ops"] * 100 if d["ops"] > 0 else 0
                a(f"  {nombre:20s}: {d['ops']:3d} ops, WR {wr:.0f}%")
        else:
            a("  Sin operaciones con estrategia registrada esta semana")

        # ── SECCIÓN 4 — APRENDIZAJE Y EVOLUCIÓN ──────────────────────────────
        a("\n\nSECCION 4 — APRENDIZAJE Y EVOLUCION")
        a(SEP2)

        a("\nEvolucion semanal:")
        header = f"  {'Semana':<12} {'Ops':>5} {'Win%':>7} {'PF':>6} {'PnL':>10}"
        a(header)
        a("  " + "-" * 44)
        for s in semanas[-8:]:
            pf_s = f"{s['pf']:.2f}" if s["pf"] != float("inf") else " inf"
            a(f"  {s['semana']:<12} {s['ops']:>5} {s['wr']:>6.1f}% {pf_s:>6} ${s['pnl']:>+8.2f}")

        a(f"\nTendencia general: {tendencia}")
        a(f"\nReentrenamientos: {len(perfs)} total")
        if perfs:
            mejoras = sum(1 for _, m in perfs if m)
            a(f"  Mejoraron:  {mejoras}")
            a(f"  Empeoraron: {len(perfs) - mejoras}")

        # ── SECCIÓN 5 — PROGRESO PERSONAL ────────────────────────────────────
        a("\n\nSECCION 5 — PROGRESO PERSONAL DEL TRADER")
        a(SEP2)

        man7 = _trades_periodo(7, manuales=True)
        m_man7 = _metricas(man7)

        if m_man7["total"] == 0:
            a("\n  Sin operaciones manuales esta semana.")
            a("  Recomendacion: registra al menos 3 operaciones en")
            a("  modo aprendizaje para construir tu historial personal.")
        else:
            a(f"\n  Operaciones manuales esta semana: {m_man7['total']}")
            a(f"  Tu win rate:    {m_man7['win_rate']:.1f}%")
            a(f"  Win rate ATLAS: {m7['win_rate']:.1f}%")
            diff = m_man7["win_rate"] - m7["win_rate"]
            ganador = "TU" if diff >= 0 else "ATLAS"
            a(f"  Quien opero mejor esta semana: {ganador} ({abs(diff):.1f}% diferencia)")

        man_all = _trades_periodo(None, manuales=True)
        m_man_all = _metricas(man_all)
        a("\n  Acumulado historico:")
        a(f"  Tus operaciones: {m_man_all['total']} | WR {m_man_all['win_rate']:.1f}%")
        a(f"  ATLAS:           {m_all['total']} | WR {m_all['win_rate']:.1f}%")

        # ── SECCIÓN 6 — CRITERIOS DE GRADUACIÓN ──────────────────────────────
        a("\n\nSECCION 6 — CRITERIOS DE GRADUACION")
        a(SEP2)

        c1 = _criterios_nivel1(m_all, semanas, errores)
        c2 = _criterios_nivel2(m_all, semanas)
        v1 = _veredicto(c1)
        v2 = _veredicto(c2)
        n1 = sum(1 for _, ok, _, _ in c1 if ok)
        n2 = sum(1 for _, ok, _, _ in c2 if ok)

        a("\nNIVEL 1 — Listo para operar en demo real (Tradovate):")
        a(_render_criterios(c1))
        a(f"\n  Criterios cumplidos: {n1} de {len(c1)}")
        a(f"  Veredicto NIVEL 1: {v1}")

        a("\nNIVEL 2 — Listo para evaluacion Apex (cuenta real):")
        a(_render_criterios(c2))
        a(f"\n  Criterios cumplidos: {n2} de {len(c2)}")
        a(f"  Veredicto NIVEL 2: {v2}")

        # ── SECCIÓN 7 — RESUMEN EJECUTIVO ─────────────────────────────────────
        a("\n\nSECCION 7 — RESUMEN EJECUTIVO")
        a(SEP2)

        wr_hist = m_all["win_rate"]
        pf_hist = m_all["pf"]
        pf_txt = f"{pf_hist:.2f}" if pf_hist != float("inf") else "N/A"

        if tendencia == "MEJORANDO":
            resumen = (
                f"ATLAS lleva {len(semanas)} semana(s) operando con win rate historico "
                f"de {wr_hist:.1f}% y profit factor de {pf_txt}. "
                f"El sistema esta mejorando consistentemente. "
                f"{n1} de {len(c1)} criterios de graduacion cumplidos para demo real."
            )
        elif tendencia == "ESTANCADO":
            resumen = (
                f"El win rate se mantuvo estable en {wr_hist:.1f}% las ultimas semanas. "
                f"El sistema necesita mas datos para mejorar. "
                f"Recomendado: verificar configuracion de confianza minima "
                f"y revisar estrategias con bajo desempeno."
            )
        elif tendencia == "EMPEORANDO":
            resumen = (
                f"El win rate muestra tendencia a la baja ({wr_hist:.1f}% historico). "
                f"Posible causa: cambio de regimen de mercado. "
                f"Recomendado: revisar pesos de estrategias y considerar "
                f"reentrenamiento con datos recientes."
            )
        else:
            if m_all["total"] == 0:
                resumen = (
                    "ATLAS aun no tiene operaciones registradas. "
                    "Inicia el motor con 'python core/atlas_runner.py' "
                    "y deja que opere al menos una semana completa."
                )
            else:
                resumen = (
                    f"Sistema con {m_all['total']} operaciones acumuladas. "
                    f"Win rate: {wr_hist:.1f}% | PF: {pf_txt}. "
                    f"Datos insuficientes para detectar tendencia clara."
                )

        a(f"\n{resumen}")

        # ── SECCIÓN 8 — DATOS PARA ANÁLISIS EXTERNO ───────────────────────────
        a("\n\nSECCION 8 — DATOS PARA ANALISIS EXTERNO")
        a(SEP2)

        wr30_v = _metricas(_trades_periodo(30, autonomas=True)).get("win_rate", 0)
        mejor_est = "N/A"
        if est_data:
            mejor_est = max(
                est_data.items(),
                key=lambda kv: kv[1]["wins"] / kv[1]["ops"] if kv[1]["ops"] > 0 else 0,
            )[0]

        acc_str = (
            f"{model.get('accuracy', 0) * 100:.1f}%" if model and model.get("accuracy") else "N/A"
        )

        a(f"\n--- DATOS CLAVE SEMANA #{semana_n} ---")
        a(f"Fecha:                  {ahora.strftime('%Y-%m-%d')}")
        a(f"Operaciones totales:    {m_all['total']}")
        a(f"Win rate 7d:            {m7['win_rate']:.1f}%")
        a(f"Win rate 30d:           {wr30_v:.1f}%")
        a(f"Win rate historico:     {wr_hist:.1f}%")
        a(f"Profit factor 7d:       {pf7_str}")
        a(f"Profit factor hist.:    {pf_txt}")
        a(f"PnL semana:             ${m7['pnl']:+.2f}")
        a(f"PnL total:              ${m_all['pnl']:+.2f}")
        a(f"Drawdown max semana:    ${m7['max_dd']:.2f}")
        a(f"Drawdown max hist.:     ${m_all['max_dd']:.2f}")
        a(f"Accuracy LSTM:          {acc_str}")
        a(f"Estrategia lider:       {mejor_est}")
        a(f"Regimen dominante:      {regimen_dom}")
        a(f"Semanas activo:         {len(semanas)}")
        a(f"Criterios demo (Nv1):   {n1}/{len(c1)}")
        a(f"Criterios real (Nv2):   {n2}/{len(c2)}")
        a(f"Estado sistema:         {salud}")
        a(f"Tendencia:              {tendencia}")
        a("--- FIN DATOS ---")

        a(f"\n{SEP}")
        a(f"Reporte generado por ATLAS | {ahora.strftime('%Y-%m-%d %H:%M UTC')}")
        a(SEP)

        return "\n".join(lines)

    # ── Reporte semanal ───────────────────────────────────────────────────────

    def generate_weekly_report(self) -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        semana_n = _semana_desde_inicio()
        contenido = self._build_report("SEMANAL", dias=7)
        ruta = REPORTS_DIR / f"reporte_semana_{semana_n}.txt"
        ruta.write_text(contenido, encoding="utf-8")
        print(f"[ReportGenerator] Reporte semanal #{semana_n} guardado en {ruta}")
        return ruta

    def generar_reporte_semanal(self) -> str:
        """Genera el reporte, lo copia a Obsidian y devuelve el contenido."""
        ruta = self.generate_weekly_report()
        contenido = ruta.read_text(encoding="utf-8")
        self._exportar_a_obsidian(contenido)
        return contenido

    def _exportar_a_obsidian(self, contenido: str) -> None:
        """Copia el reporte a Sesiones/ y actualiza Wiki/historial-operaciones.md."""
        try:
            cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
        if not cfg.get("obsidian", {}).get("activo", False):
            return

        vault = Path(cfg["obsidian"]["vault_path"])
        ahora = _now()
        fecha_str = ahora.strftime("%Y-%m-%d")
        semana_n = _semana_desde_inicio()

        t7 = _trades_periodo(7, autonomas=True)
        t_all = _trades_periodo(None, autonomas=True)
        m7 = _metricas(t7)
        m_all = _metricas(t_all)
        model = _model_info()
        acc = f"{model['accuracy'] * 100:.1f}" if model.get("accuracy") else "N/A"
        pf7 = f"{m7['pf']:.2f}" if m7["pf"] != float("inf") else "inf"

        # ── 1. Sesiones/reporte-semana-{fecha}.md ────────────────────────────
        sesiones_dir = vault / "Sesiones"
        sesiones_dir.mkdir(exist_ok=True)

        frontmatter = (
            f"---\n"
            f"tipo: reporte-semanal\n"
            f"fecha: {fecha_str}\n"
            f"semana: {semana_n}\n"
            f"operaciones: {m7['total']}\n"
            f"win_rate: {m7['win_rate']:.1f}\n"
            f"pnl_total: {m7['pnl']:.2f}\n"
            f"lstm_accuracy: {acc}\n"
            f"---\n\n"
        )
        ruta_obs = sesiones_dir / f"reporte-semana-{fecha_str}.md"
        ruta_obs.write_text(frontmatter + contenido, encoding="utf-8")
        logger.info("[ReportGenerator] Obsidian Sesiones: %s", ruta_obs.name)

        # ── 2. Wiki/historial-operaciones.md — fila semanal ──────────────────
        historial = vault / "Wiki" / "historial-operaciones.md"
        if not historial.exists():
            return

        nueva_fila = (
            f"| {fecha_str} | Semana #{semana_n} | {m7['total']} | "
            f"{m7['win_rate']:.1f}% | {pf7} | ${m7['pnl']:+.2f} | "
            f"{m_all['total']} ops / ${m_all['pnl']:+.2f} |"
        )
        texto = historial.read_text(encoding="utf-8")
        MARKER = "## Resumen semanal"

        if MARKER in texto:
            lines = texto.split("\n")
            last_row = next(
                (i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("|")), None
            )
            if last_row is not None:
                lines.insert(last_row + 1, nueva_fila)
                historial.write_text("\n".join(lines), encoding="utf-8")
        else:
            tabla = (
                "\n\n## Resumen semanal\n\n"
                "| Fecha | Semana | Ops 7d | WR 7d | PF 7d | PnL 7d | Acumulado |\n"
                "|-------|--------|--------|-------|-------|--------|-----------|\n"
                f"{nueva_fila}\n"
            )
            historial.write_text(texto + tabla, encoding="utf-8")
        logger.info("[ReportGenerator] Obsidian historial-operaciones.md actualizado.")

    # ── Resumen corto para Telegram (el reporte completo no cabe en un mensaje) ──

    def resumen_telegram(self) -> dict:
        """Métricas clave de la semana — versión condensada del reporte completo,
        pensada para un único mensaje de Telegram (el .txt completo supera por
        mucho el límite de 4096 caracteres de la API)."""
        t7 = _trades_periodo(7, autonomas=True)
        t_all = _trades_periodo(None, autonomas=True)
        m7 = _metricas(t7)
        m_all = _metricas(t_all)
        semanas = _semanas_historico()
        tendencia = _tendencia_4semanas(semanas)
        _, errores, _ = _activity_semana()
        c1 = _criterios_nivel1(m_all, semanas, errores)
        c2 = _criterios_nivel2(m_all, semanas)
        return {
            "semana_n": _semana_desde_inicio(),
            "ops": m7["total"],
            "wins": m7["wins"],
            "wr": m7["win_rate"],
            "pf": m7["pf"],
            "pnl_semana": m7["pnl"],
            "pnl_total": m_all["pnl"],
            "tendencia": tendencia,
            "n1": sum(1 for _, ok, _, _ in c1 if ok),
            "total1": len(c1),
            "n2": sum(1 for _, ok, _, _ in c2 if ok),
            "total2": len(c2),
        }

    # ── Reporte mensual ───────────────────────────────────────────────────────

    def generate_monthly_report(self) -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        ahora = _now()
        mes_str = ahora.strftime("%Y-%m")

        base = self._build_report("MENSUAL", dias=30)

        # Sección extra: top 3 mejores y peores del mes
        t30 = _trades_periodo(30, autonomas=True)
        extra = ["\n\nSECCION EXTRA — TOP OPERACIONES DEL MES", SEP2]

        sorted_pnl = sorted(t30, key=lambda t: float(t[6] or 0), reverse=True)
        extra.append("\nTop 3 mejores operaciones:")
        for t in sorted_pnl[:3]:
            extra.append(
                f"  #{t[0]} | {str(t[1])[:16]} | {t[3]} | "
                f"PnL ${float(t[6] or 0):+.2f} | {t[8] or '—'}"
            )

        extra.append("\nTop 3 peores operaciones:")
        for t in sorted_pnl[-3:]:
            extra.append(
                f"  #{t[0]} | {str(t[1])[:16]} | {t[3]} | "
                f"PnL ${float(t[6] or 0):+.2f} | {t[8] or '—'}"
            )

        # Proyección
        semanas = _semanas_historico()
        if len(semanas) >= 2:
            wrs = [s["wr"] for s in semanas[-4:]]
            avg_mejora_sem = (wrs[-1] - wrs[0]) / len(wrs) if len(wrs) > 1 else 0
            sems_para_52 = max(0, (52 - wrs[-1]) / avg_mejora_sem) if avg_mejora_sem > 0 else 0
            extra.append("\nProyeccion:")
            if sems_para_52 > 0:
                extra.append(f"  A ritmo actual, alcanzaria WR 52% en ~{sems_para_52:.0f} semanas")
            else:
                extra.append("  Ya supera o mantiene WR >= 52%")

        contenido = base + "\n" + "\n".join(extra)
        ruta = REPORTS_DIR / f"reporte_mensual_{mes_str}.txt"
        ruta.write_text(contenido, encoding="utf-8")
        print(f"[ReportGenerator] Reporte mensual {mes_str} guardado en {ruta}")
        return ruta

    # ── Listar reportes ───────────────────────────────────────────────────────

    @staticmethod
    def listar_reportes() -> list[dict]:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        archivos = sorted(REPORTS_DIR.glob("*.txt"), reverse=True)
        result = []
        for a in archivos:
            stat = a.stat()
            result.append(
                {
                    "nombre": a.name,
                    "ruta": str(a),
                    "size_kb": round(stat.st_size / 1024, 1),
                    "fecha": datetime.fromtimestamp(stat.st_mtime, tz=UTC).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                }
            )
        return result

    @staticmethod
    def leer_ultimo_reporte() -> str | None:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        archivos = sorted(REPORTS_DIR.glob("*.txt"), reverse=True)
        if not archivos:
            return None
        return archivos[0].read_text(encoding="utf-8")


if __name__ == "__main__":
    r = ReportGenerator()
    ruta = r.generate_weekly_report()
    print(f"OK — {ruta}")
    texto = ruta.read_text(encoding="utf-8")
    print(texto[:800])
