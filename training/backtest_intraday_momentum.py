"""Generador de candidatos "momentum intradía" (Gao, Han, Li & Zhou, JFE 2018).

Tercer setup del harness "valida mi idea". La afirmación del paper: el retorno
de la primera media hora predice el de la última media hora (índices, SPY
1993-2013). Réplica 2024 en acciones individuales salió débil — por eso se
examina en NQ antes de creérselo.

Definición PRE-DECLARADA (vault: material-de-estudio-2026-07, fijada ANTES de
correr; sin optimizar):
  - Señal: r1 = cierre 09:59 − apertura 09:30 ET (solo RTH, SIN gap overnight —
    nuestra evidencia dice que la deriva vive de noche y contaminaría la señal).
  - Entrada: cierre de la vela de 15:30 ET, en la dirección de sign(r1).
  - Salida: cierre de 15:55 ET. Sin stop (tenencia de 25 min, como el paper).
  - Sin umbral de |r1|: todos los días con r1 != 0. Un candidato por día.
  - `magnitud` = |r1| en pts (permite filtros del alumno por fuerza de señal);
    `aligned` = la dirección de la señal coincide con la de la sesión hasta
    las 15:30 (cierre 15:30 vs apertura 09:30).
MNQ $2/punto, neto de COSTO_RT. El main() corre el EXAMEN del pool completo:
bootstrap IC95 + permutación de SIGNOS (¿la señal supera a dirección aleatoria
en los MISMOS días?) + walk-forward train(≤2023)/test(≥2024).
"""

import glob
import json
import sys
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from training.backtest_orb_filtros import (  # noqa: E402
    COSTO_RT,
    DIAS,
    VALOR_PUNTO,
    _cargar_1m_et,
    metricas,
)

P1_START, P1_END = time(9, 30), time(9, 59)  # primera media hora RTH
ENTRY_T, EOD_T = time(15, 30), time(15, 55)  # última media hora (hasta 15:55)
COSTO_PTS = COSTO_RT / VALOR_PUNTO


def simular_dia_momentum(dia: pd.DataFrame) -> dict | None:
    """Un candidato por día: seguir en la última media hora el signo de la
    primera (función pura). None si faltan tramos o r1 == 0."""
    primera = dia.between_time(P1_START, P1_END)
    tramo = dia.between_time(ENTRY_T, EOD_T)
    if len(primera) < 25 or len(tramo) < 20:
        return None
    r1 = float(primera["close"].iloc[-1] - primera["open"].iloc[0])
    if r1 == 0:
        return None
    side = "BUY" if r1 > 0 else "SELL"
    entry = float(tramo["close"].iloc[0])
    salida = float(tramo["close"].iloc[-1])
    pnl_pts = (salida - entry) if side == "BUY" else (entry - salida)
    sesion_up = entry > float(primera["open"].iloc[0])
    return {
        "fecha": dia.index[0].strftime("%Y-%m-%d"),
        "weekday": dia.index[0].weekday(),
        "side": side,
        "dir_up": r1 > 0,
        "aligned": (side == "BUY") == sesion_up,
        "magnitud": round(abs(r1), 1),
        "move_pts": round(salida - entry, 2),  # movimiento SIN dirección (para permutar signos)
        "pnl_pts": round(pnl_pts, 2),
        "pnl_usd": round(pnl_pts * VALOR_PUNTO, 2),
        "ganadora": pnl_pts > 0,
    }


def simular_todos_momentum(verbose: bool = True) -> list[dict]:
    """Mismo contrato de salida que los otros generadores del harness."""
    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    if verbose:
        print(f"Cargando {len(csvs)} años de datos 1m...")
    trades = []
    for csv in csvs:
        df = _cargar_1m_et(csv)
        for fecha, dia in df.groupby(df.index.date):
            if pd.Timestamp(fecha).weekday() >= 5:
                continue
            t = simular_dia_momentum(dia)
            if t:
                trades.append(t)
        if verbose:
            print(f"  {Path(csv).name}: acumulados {len(trades)} trades momentum")
    return trades


def gate_permutacion_signos(
    moves: list[float], obs_media: float, B: int, rng: np.random.Generator
) -> dict:
    """¿Seguir la señal supera a elegir dirección AL AZAR en los mismos días?
    Null: signo aleatorio por día sobre el mismo movimiento 15:30→15:55.
    p = P(media_azar >= media_observada), ambos netos de costos."""
    arr = np.asarray(moves, dtype=float)
    sims = np.empty(B)
    for b in range(B):
        signos = rng.choice([-1.0, 1.0], size=len(arr))
        sims[b] = float((signos * arr).mean()) - COSTO_PTS
    p = (np.sum(sims >= obs_media) + 1) / (B + 1)
    return {"p": round(float(p), 4), "significativo": bool(p < 0.05)}


def main():
    from training.validar_idea import gate_bootstrap, gate_walkforward

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    trades = simular_todos_momentum()
    print(f"\nTotal candidatos momentum intradía: {len(trades)}")
    m = metricas(trades)
    print(
        f"Pool: N={m['n']}  WR={m['wr']}%  PnL=${m['pnl']:+,.0f}  "
        f"Avg=${m['avg']:+.1f}  PF={m['pf']}"
    )

    print("\nDesglose por día de semana:")
    for wd in range(5):
        md = metricas([t for t in trades if t["weekday"] == wd])
        pf = f"{md['pf']:.2f}" if md["pf"] is not None else "-"
        print(f"  {DIAS[wd]}: N={md['n']}  WR={md['wr']}%  Avg=${md['avg']:+.1f}  PF={pf}")

    # ── Examen pre-declarado del POOL (la afirmación del paper) ──────────────
    rng = np.random.default_rng(42)
    netos = [t["pnl_pts"] - COSTO_PTS for t in trades]  # en PUNTOS netos
    moves = [t["move_pts"] for t in trades]
    obs_media = float(np.mean(netos))

    boot = gate_bootstrap(netos, B=10000, rng=rng)
    perm = gate_permutacion_signos(moves, obs_media, B=10000, rng=rng)
    wf = gate_walkforward(trades)

    votos = int(boot["excluye_0"] + perm["significativo"] + wf["ambos_pf_mayor_1"])
    veredicto = (
        "SÍ — edge limpio (3/3)"
        if votos == 3
        else ("PROMETEDOR (2/3)" if votos == 2 else "NO — probable azar (≤1/3)")
    )
    pf_tr, pf_te = wf["train"]["pf"], wf["test"]["pf"]
    print("\nExamen del pool (afirmación del paper, pre-declarada):")
    print(
        f"  [{'✅' if boot['excluye_0'] else '❌'}] Bootstrap media neta (pts): "
        f"IC95% [{boot['ic95'][0]:+.2f}, {boot['ic95'][1]:+.2f}]"
    )
    print(f"  [{'✅' if perm['significativo'] else '❌'}] Permutación de signos: p={perm['p']:.4f}")
    print(
        f"  [{'✅' if wf['ambos_pf_mayor_1'] else '❌'}] Walk-forward: "
        f"train PF={pf_tr} (N={wf['train']['n']}) / test PF={pf_te} (N={wf['test']['n']})"
    )
    print(f"\n>>> VEREDICTO: {veredicto}  ({votos}/3)")

    out = BASE / "storage" / "backtest_intraday_momentum.json"
    out.write_text(
        json.dumps(
            {
                "pool": m,
                "examen": {
                    "bootstrap": boot,
                    "permutacion_signos": perm,
                    "walk_forward": wf,
                    "votos": votos,
                    "veredicto": veredicto,
                },
                "n_total": len(trades),
                "definicion": "r1 = cierre 09:59 - apertura 09:30 ET (solo RTH); entrada "
                "cierre 15:30 en sign(r1); salida cierre 15:55; sin stop; sin umbral; "
                "MNQ $2/pt; neto $3 RT",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {out}")


if __name__ == "__main__":
    main()
