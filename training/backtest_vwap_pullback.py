"""Generador de candidatos "retroceso a VWAP" sobre NQ (Databento 1m, 2019-2026).

Segundo setup del harness "valida mi idea" (Fase C). El primero fue el ORB
(`backtest_orb_filtros.py`); este cubre la familia de ideas ancladas en el VWAP —
justo la habilidad "anclaje en niveles" del currículo del Profesor.

Definición PRE-DECLARADA (fija, sin optimizar — el harness valida FILTROS sobre
este pool, no afina el setup):
  - Sesión RTH 09:30-15:55 ET. VWAP acumulado desde 09:30 con precio típico
    (H+L+C)/3 ponderado por volumen.
  - Extensión: desde las 10:00, el primer cierre a >= EXT_MIN pts del VWAP fija
    el lado (arriba -> BUY el retroceso; abajo -> SELL).
  - Entrada: el primer toque posterior del VWAP (low<=vwap para BUY, high>=vwap
    para SELL) dentro de 10:30-15:00 ET, al cierre de esa vela. Un trade por día.
  - Stop fijo: STOP_PTS desde la entrada. Salida: stop intradía o cierre 15:55 ET.
  - `aligned`: la pendiente del VWAP (últimos 30 min) va a favor del lado.
  - `magnitud`: máxima extensión |cierre-VWAP| alcanzada antes del toque.
MNQ $2/punto. Sin dependencias nuevas (pandas + numpy + la infra ORB existente).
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

from training.backtest_orb_filtros import DIAS, metricas  # noqa: E402

VALOR_PUNTO = 2.0  # MNQ $/punto
RTH_START, RTH_END = time(9, 30), time(15, 55)
EXT_DESDE = time(10, 0)  # la extensión cuenta desde aquí (VWAP ya establecido)
ENTRY_START, ENTRY_END = time(10, 30), time(15, 0)
EXT_MIN = 30.0  # pts mínimos de extensión sobre el VWAP antes del retroceso
STOP_PTS = 30.0  # stop fijo desde la entrada (pre-declarado, no optimizado)


def _cargar_1m_et(csv_path: str) -> pd.DataFrame:
    """Como el loader del ORB pero conservando el volumen (necesario para VWAP)."""
    d = pd.read_csv(csv_path)
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
    d = d.set_index("timestamp").sort_index()
    d.index = d.index.tz_convert("America/New_York")
    return d[["open", "high", "low", "close", "volume"]].astype(float)


def simular_dia_vwap(dia: pd.DataFrame) -> dict | None:
    """Simula el retroceso a VWAP de un día (función pura). None si no hay setup."""
    rth = dia.between_time(RTH_START, RTH_END)
    if len(rth) < 200 or "volume" not in rth.columns:
        return None
    vol = rth["volume"].to_numpy(dtype=float)
    if vol.sum() <= 0:
        return None
    h = rth["high"].to_numpy(dtype=float)
    low = rth["low"].to_numpy(dtype=float)
    c = rth["close"].to_numpy(dtype=float)
    tp = (h + low + c) / 3.0
    cumv = np.cumsum(vol)
    vwap = np.cumsum(tp * vol) / np.maximum(cumv, 1e-9)
    horas = rth.index.time

    # 1) Primera extensión >= EXT_MIN fija el lado del día.
    lado = None
    i_ext = None
    for i in range(len(rth)):
        if horas[i] < EXT_DESDE:
            continue
        if horas[i] > ENTRY_END:
            break
        d = c[i] - vwap[i]
        if abs(d) >= EXT_MIN:
            lado = "BUY" if d > 0 else "SELL"
            i_ext = i
            break
    if lado is None:
        return None

    # 2) Primer toque del VWAP tras la extensión (en vela POSTERIOR, dentro de la ventana).
    i_in = None
    ext_max = 0.0
    for i in range(i_ext, len(rth)):
        if horas[i] > ENTRY_END:
            break
        d = c[i] - vwap[i]
        ext_max = max(ext_max, d if lado == "BUY" else -d)
        toca = low[i] <= vwap[i] if lado == "BUY" else h[i] >= vwap[i]
        if toca and i > i_ext and horas[i] >= ENTRY_START:
            i_in = i
            break
    if i_in is None:
        return None

    entry = float(c[i_in])
    stop = entry - STOP_PTS if lado == "BUY" else entry + STOP_PTS

    # Régimen del día hasta la entrada (Lee 2025, SSRN 6438039): cambios de signo
    # de (cierre-VWAP) desde las 10:00 ET hasta la vela ANTERIOR a la entrada.
    # Pocos cruces = día de un solo lado (tendencial); muchos = reversivo.
    cruces = 0
    signo_prev = 0
    for i in range(len(rth)):
        if horas[i] < EXT_DESDE:
            continue
        if i >= i_in:
            break
        d = c[i] - vwap[i]
        s = 1 if d > 0 else (-1 if d < 0 else 0)
        if s == 0:
            continue  # cero hereda el signo previo
        if signo_prev != 0 and s != signo_prev:
            cruces += 1
        signo_prev = s

    # 3) Salida: stop intradía o cierre de sesión.
    salida = None
    for i in range(i_in + 1, len(rth)):
        if lado == "BUY" and low[i] <= stop:
            salida = stop
            break
        if lado == "SELL" and h[i] >= stop:
            salida = stop
            break
    if salida is None:
        salida = float(c[-1])

    pnl_pts = (salida - entry) if lado == "BUY" else (entry - salida)
    j = max(0, i_in - 30)
    dir_up = bool(vwap[i_in] > vwap[j])  # pendiente del VWAP (30 min)
    aligned = (lado == "BUY") == dir_up
    return {
        "fecha": rth.index[0].strftime("%Y-%m-%d"),
        "weekday": rth.index[0].weekday(),
        "side": lado,
        "dir_up": dir_up,
        "aligned": bool(aligned),
        "magnitud": round(float(ext_max), 1),
        "cruces_vwap": int(cruces),
        "pnl_pts": round(float(pnl_pts), 2),
        "pnl_usd": round(float(pnl_pts) * VALOR_PUNTO, 2),
        "ganadora": pnl_pts > 0,
    }


def simular_todos_vwap(verbose: bool = True) -> list[dict]:
    """Simula el retroceso a VWAP sobre todos los años Databento (mismo contrato
    de salida que `backtest_orb_filtros.simular_todos`, con `magnitud` en vez de
    `orb_range`)."""
    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    if verbose:
        print(f"Cargando {len(csvs)} años de datos 1m...")
    trades = []
    for csv in csvs:
        df = _cargar_1m_et(csv)
        for fecha, dia in df.groupby(df.index.date):
            if pd.Timestamp(fecha).weekday() >= 5:
                continue
            t = simular_dia_vwap(dia)
            if t:
                trades.append(t)
        if verbose:
            print(f"  {Path(csv).name}: acumulados {len(trades)} trades VWAP")
    return trades


def main():
    trades = simular_todos_vwap()
    print(f"\nTotal candidatos retroceso-a-VWAP: {len(trades)}")

    variantes = {
        "Baseline (todos)": trades,
        "Solo BUY": [t for t in trades if t["side"] == "BUY"],
        "Solo SELL": [t for t in trades if t["side"] == "SELL"],
        "A favor de pendiente VWAP": [t for t in trades if t["aligned"]],
        "Contra pendiente VWAP": [t for t in trades if not t["aligned"]],
        "Extensión >= 50 pts": [t for t in trades if t["magnitud"] >= 50],
    }
    print("\n" + "=" * 74)
    print(f"{'Variante':<30}{'N':>6}{'WinRate':>9}{'PnL$':>11}{'Avg$':>8}{'PF':>7}")
    print("-" * 74)
    resultados = {}
    for nombre, sub in variantes.items():
        m = metricas(sub)
        resultados[nombre] = m
        wr = f"{m['wr']:.1f}%" if m["wr"] is not None else "-"
        pf = f"{m['pf']:.2f}" if m["pf"] is not None else "-"
        print(f"{nombre:<30}{m['n']:>6}{wr:>9}{m['pnl']:>+11,.0f}{m['avg']:>+8.1f}{pf:>7}")
    print("=" * 74)

    print("\nDesglose por día de semana (baseline):")
    por_dia = {}
    for wd in range(5):
        m = metricas([t for t in trades if t["weekday"] == wd])
        por_dia[DIAS[wd]] = m
        wr = f"{m['wr']:.1f}%" if m["wr"] is not None else "-"
        pf = f"{m['pf']:.2f}" if m["pf"] is not None else "-"
        print(f"{DIAS[wd]:<6}{m['n']:>6}{wr:>9}{m['pnl']:>+11,.0f}{m['avg']:>+8.1f}{pf:>7}")

    out = BASE / "storage" / "backtest_vwap_pullback.json"
    out.write_text(
        json.dumps(
            {
                "variantes": resultados,
                "por_dia": por_dia,
                "n_total": len(trades),
                "definicion": "VWAP RTH desde 09:30 ET; extensión >=30pts desde 10:00 fija "
                "lado; entrada al primer toque del VWAP 10:30-15:00; stop fijo 30pts; "
                "salida 15:55 ET; MNQ $2/pt",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {out}")


if __name__ == "__main__":
    main()
