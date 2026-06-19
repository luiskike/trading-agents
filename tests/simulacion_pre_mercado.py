#!/usr/bin/env python3
"""
Simulacion completa pre-mercado — ATLAS
Verifica: SQLite, agentes, heartbeat y 3 escenarios de senal.
No modifica datos de produccion.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Forzar UTF-8 en stdout para que los emojis y caracteres especiales funcionen en Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Habilitar ANSI en Windows
os.system("")

GREEN = "\033[92m"
RED = "\033[91m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"

OK = f"{GREEN}✅{RESET}"
FAIL = f"{RED}❌{RESET}"
SEP = "═" * 51
SEP2 = "─" * 51

_results: dict = {}


# ─── 1. SQLite ──────────────────────────────────────────────


def check_sqlite() -> None:
    from data.db import connect

    with connect() as conn:
        r1h = conn.execute(
            "SELECT COUNT(*), MAX(timestamp) FROM market_data WHERE interval='1h'"
        ).fetchone()
        r1m = conn.execute(
            "SELECT COUNT(*), MAX(timestamp) FROM market_data WHERE interval='1m'"
        ).fetchone()

    count_1h, max_1h = r1h[0], (r1h[1] or "—")[:19]
    count_1m, max_1m = r1m[0], (r1m[1] or "—")[:19]

    print(f"\n{SEP2}")
    print(f"  {BOLD}1. SQLite{RESET}")
    print(SEP2)
    print(f"  Velas 1h : {OK if count_1h > 0 else FAIL}  {count_1h:>7,} filas  →  {max_1h}")
    print(f"  Velas 1m : {OK if count_1m > 0 else FAIL}  {count_1m:>7,} filas  →  {max_1m}")

    _results["db_ok"] = count_1h > 100
    _results["count_1h"] = count_1h
    _results["count_1m"] = count_1m
    _results["fecha_1h"] = max_1h
    _results["fecha_1m"] = max_1m


# ─── 2. Heartbeat ───────────────────────────────────────────


def check_heartbeat() -> None:
    from data.db import leer_heartbeat

    hb = leer_heartbeat()

    print(f"\n{SEP2}")
    print(f"  {BOLD}2. Heartbeat{RESET}")
    print(SEP2)

    if hb:
        ciclos = hb.get("ciclos_completados", 0)
        precio = hb.get("ultimo_precio", 0)
        ultimo = hb.get("ultimo_ciclo")
        ts_str = ultimo.strftime("%Y-%m-%d %H:%M:%S") if ultimo else "—"
        print(f"  Estado   : {OK}  EXISTE")
        print(f"  Último   : {ts_str}  |  precio={precio:,.2f}  |  ciclos={ciclos:,}")
        _results["hb_ok"] = True
        _results["hb_ciclos"] = ciclos
    else:
        print(f"  Estado   : {FAIL}  NO EXISTE  (motor nunca ha corrido)")
        _results["hb_ok"] = False
        _results["hb_ciclos"] = 0


# ─── 3. Agentes ─────────────────────────────────────────────


def check_agents() -> None:
    print(f"\n{SEP2}")
    print(f"  {BOLD}3. Agentes{RESET}")
    print(SEP2)

    specs = [
        ("TechnicalAgent", "agents.technical_agent"),
        ("PredictionAgent", "agents.prediction_agent"),
        ("RiskAgent", "agents.risk_agent"),
        ("SignalAgent", "agents.signal_agent"),
    ]

    ok_count = 0
    for nombre, modulo in specs:
        try:
            mod = __import__(modulo, fromlist=[nombre])
            getattr(mod, nombre)
            print(f"  {nombre:22s} : {OK}")
            ok_count += 1
        except Exception as exc:
            print(f"  {nombre:22s} : {FAIL}  ({type(exc).__name__}: {exc})")

    _results["agentes_ok"] = ok_count == len(specs)
    _results["agentes_n"] = ok_count
    _results["agentes_tot"] = len(specs)


# ─── 4. Escenarios ──────────────────────────────────────────


def _simular(
    tech_score: float,
    prob_subida: float,
    votos: list[str],
    regimen: str,
    lider_fav: bool,
    lider_desfav: bool,
    momento: str,
) -> tuple[str, float, dict, int]:
    """Aplica la formula de 5 factores del SignalAgent con valores sinteticos."""

    # Candidato (replica exacta de signal_agent.py)
    if tech_score > 0 and prob_subida >= 0.5:
        candidato = "BUY"
    elif tech_score < 0 and prob_subida <= 0.5:
        candidato = "SELL"
    else:
        candidato = "HOLD"

    f1 = (tech_score + 1.0) / 2.0 * 0.25
    f2 = prob_subida * 0.25

    n_total = len(votos)
    if candidato != "HOLD" and n_total > 0:
        n_favor = sum(1 for v in votos if v == candidato)
        f3 = (n_favor / n_total) * 0.25
    else:
        n_favor = 0
        f3 = 0.0

    if regimen == "ALTA_VOLATILIDAD":
        f4 = 0.0
    elif lider_fav:
        f4 = 0.15
    elif lider_desfav:
        f4 = 0.0
    else:
        f4 = 0.075

    if momento in ("MEDIA_MANANA", "TARDE"):
        f5 = 0.10
    elif momento == "APERTURA":
        f5 = 0.05
    else:
        f5 = 0.0

    confianza = min(1.0, f1 + f2 + f3 + f4 + f5)

    if confianza > 0.55 and candidato == "BUY":
        senal = "BUY"
    elif confianza > 0.55 and candidato == "SELL":
        senal = "SELL"
    else:
        senal = "HOLD"

    return senal, confianza, {"f1": f1, "f2": f2, "f3": f3, "f4": f4, "f5": f5}, n_favor


def run_scenarios() -> None:
    print(f"\n{SEP2}")
    print(f"  {BOLD}4. Escenarios de senal  (formula 5 factores){RESET}")
    print(SEP2)

    esc: dict = {}

    # ── Escenario 1: BUY fuerte ──────────────────────────────
    print(f"\n  {CYAN}Escenario 1 — Alcista fuerte  (esperado BUY >55%){RESET}")
    s1, c1, d1, v1 = _simular(
        tech_score=+0.80,
        prob_subida=0.75,
        votos=["BUY", "BUY", "BUY", "BUY", "HOLD"],
        regimen="TENDENCIA_ALCISTA_FUERTE",
        lider_fav=True,
        lider_desfav=False,
        momento="MEDIA_MANANA",
    )
    ok1 = s1 == "BUY" and c1 > 0.55
    print(f"  → {BOLD}{s1}{RESET}  {c1:.1%}  {OK if ok1 else FAIL}")
    print(
        f"     F1={d1['f1']:.3f}  F2={d1['f2']:.3f}  F3={d1['f3']:.3f}  "
        f"F4={d1['f4']:.3f}  F5={d1['f5']:.3f}  |  votos: {v1}/5 a favor"
    )
    esc[1] = {"senal": s1, "confianza": c1, "ok": ok1}

    # ── Escenario 2: SELL fuerte ─────────────────────────────
    print(f"\n  {CYAN}Escenario 2 — Bajista fuerte   (esperado SELL >55%){RESET}")
    s2, c2, d2, v2 = _simular(
        tech_score=-0.75,
        prob_subida=0.22,
        votos=["SELL", "SELL", "SELL", "SELL", "SELL"],
        regimen="TENDENCIA_BAJISTA_FUERTE",
        lider_fav=True,
        lider_desfav=False,
        momento="TARDE",
    )
    ok2 = s2 == "SELL" and c2 > 0.55
    print(f"  → {BOLD}{s2}{RESET}  {c2:.1%}  {OK if ok2 else FAIL}")
    print(
        f"     F1={d2['f1']:.3f}  F2={d2['f2']:.3f}  F3={d2['f3']:.3f}  "
        f"F4={d2['f4']:.3f}  F5={d2['f5']:.3f}  |  votos: {v2}/5 a favor"
    )
    esc[2] = {"senal": s2, "confianza": c2, "ok": ok2}

    # ── Escenario 3: HOLD (senales divergentes) ──────────────
    print(f"\n  {CYAN}Escenario 3 — Senales mixtas    (esperado HOLD <55%){RESET}")
    s3, c3, d3, _ = _simular(
        tech_score=+0.25,
        prob_subida=0.45,  # tech+ pero pred< 0.5 → candidato=HOLD
        votos=["BUY", "SELL", "HOLD", "HOLD", "SELL"],
        regimen="RANGO_LATERAL",
        lider_fav=False,
        lider_desfav=True,
        momento="PRE_MARKET",
    )
    ok3 = s3 == "HOLD" and c3 < 0.55
    print(f"  → {BOLD}{s3}{RESET}  {c3:.1%}  {OK if ok3 else FAIL}")
    print(
        f"     F1={d3['f1']:.3f}  F2={d3['f2']:.3f}  F3={d3['f3']:.3f}  "
        f"F4={d3['f4']:.3f}  F5={d3['f5']:.3f}  |  candidato=HOLD (tech/pred divergen)"
    )
    esc[3] = {"senal": s3, "confianza": c3, "ok": ok3}

    _results["escenarios"] = esc


# ─── 5. Resumen final ────────────────────────────────────────


def print_summary() -> None:
    esc = _results.get("escenarios", {})

    sistema_ok = (
        _results.get("db_ok", False)
        and _results.get("agentes_ok", False)
        and all(v.get("ok") for v in esc.values())
    )

    def _senal_str(key: int) -> str:
        e = esc.get(key, {})
        icon = OK if e.get("ok") else FAIL
        return f"{e.get('senal', '?')} {e.get('confianza', 0):.1%} {icon}"

    hb_ok = _results.get("hb_ok", False)
    hb_str = f"{OK}  ciclos={_results.get('hb_ciclos', 0):,}" if hb_ok else FAIL

    ag_ok = _results.get("agentes_ok", False)
    ag_n = _results.get("agentes_n", 0)
    ag_t = _results.get("agentes_tot", 4)
    ag_str = f"{OK}  ({ag_n}/{ag_t})" if ag_ok else f"{FAIL}  ({ag_n}/{ag_t})"

    d1h_ok = _results.get("count_1h", 0) > 0
    d1m_ok = _results.get("count_1m", 0) > 0
    sistema_str = (
        f"{GREEN}{BOLD}LISTO{RESET}" if sistema_ok else f"{RED}{BOLD}NECESITA AJUSTES{RESET}"
    )

    print(f"\n{SEP}")
    print(f"  {BOLD}SIMULACIÓN COMPLETA{RESET}")
    print(SEP)
    print(f"  {'Agentes:':<16} {ag_str}")
    print(f"  {'Datos 1h:':<16} {OK if d1h_ok else FAIL}  {_results.get('fecha_1h', '—')}")
    print(f"  {'Datos 1m:':<16} {OK if d1m_ok else FAIL}  {_results.get('fecha_1m', '—')}")
    print(f"  {'Heartbeat:':<16} {hb_str}")
    print(f"  {'Escenario 1:':<16} {_senal_str(1)}  (esperado BUY >55%)")
    print(f"  {'Escenario 2:':<16} {_senal_str(2)}  (esperado SELL >55%)")
    print(f"  {'Escenario 3:':<16} {_senal_str(3)}  (esperado HOLD <55%)")
    print(f"  {'Sistema:':<16} {sistema_str}")
    print(SEP)


# ─── Main ────────────────────────────────────────────────────


def main() -> None:
    print(f"\n{SEP}")
    print(f"  {BOLD}SIMULACIÓN PRE-MERCADO — ATLAS{RESET}")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(SEP)

    check_sqlite()
    check_heartbeat()
    check_agents()
    run_scenarios()
    print_summary()

    esc = _results.get("escenarios", {})
    all_ok = (
        _results.get("db_ok", False)
        and _results.get("agentes_ok", False)
        and all(v.get("ok") for v in esc.values())
    )
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
