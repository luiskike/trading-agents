"""
Backtest de los FILTROS ORB de tradingstats sobre el ORB estilo ATLAS.

Pregunta: ¿los filtros de contexto (dirección interna del ORB y día de semana)
mejoran el ORB de ATLAS sobre NQ? Simula un ORB intradía (alineado con la
disciplina Apex: plano al cierre) sobre los datos Databento 1m 2019-2026 y compara:
  - Baseline: todos los breakouts del ORB.
  - F1 (dirección): solo breakouts alineados con la dirección interna del ORB
    (cierre del rango vs su punto medio). tradingstats: predice el break 77-80%.
  - F2 (día): excluir miércoles (más chop); variante solo lunes/viernes.
  - F1+F2.
Además desglosa por día de semana para confirmar/refutar el hallazgo en NQ.

Definición ORB (estilo ATLAS): rango = high/low de 09:30-11:00 ET; entrada en el
primer cierre de 1m que rompe el rango (11:00-13:00 ET); stop = lado opuesto del
rango; salida al cierre (15:55 ET) si no salta el stop. MNQ = $2/punto.
NO usa dependencias nuevas (pandas + numpy).
"""

import glob
import json
from datetime import time
from pathlib import Path

import pandas as pd

BASE = Path(__file__).parent.parent
VALOR_PUNTO = 2.0  # MNQ $/punto
MIN_RANGE_PTS = 50  # mismo umbral que orb_strategy.py
OR_START, OR_END = time(9, 30), time(11, 0)
ENTRY_END = time(13, 0)
EOD = time(15, 55)
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie"]


def _cargar_1m_et(csv_path: str) -> pd.DataFrame:
    d = pd.read_csv(csv_path)
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
    d = d.set_index("timestamp").sort_index()
    d.index = d.index.tz_convert("America/New_York")
    cols = ["open", "high", "low", "close"]
    if "volume" in d.columns:
        cols.append("volume")
    return d[cols].astype(float)


# Ventana pre-declarada del "volumen relativo del día" (paper Stocks in Play,
# SSRN 4729284): participación de la primera hora RTH vs las 20 sesiones previas.
VOL_REL_START, VOL_REL_END = time(9, 30), time(10, 29)
VOL_REL_VENTANA = 20  # sesiones previas para la media


def _vol_primera_hora(dia: pd.DataFrame) -> float | None:
    """Volumen 09:30-10:29 ET del día (None si no hay columna volume o es 0)."""
    if "volume" not in dia.columns:
        return None
    v = float(dia.between_time(VOL_REL_START, VOL_REL_END)["volume"].sum())
    return v if v > 0 else None


def simular_dia(dia: pd.DataFrame, vol_rel: float | None = None) -> dict | None:
    or_bars = dia.between_time(OR_START, OR_END)
    if len(or_bars) < 30:
        return None
    orb_high = or_bars["high"].max()
    orb_low = or_bars["low"].min()
    orb_range = orb_high - orb_low
    if orb_range < MIN_RANGE_PTS:
        return None
    midpoint = (orb_high + orb_low) / 2.0
    or_close = float(or_bars["close"].iloc[-1])
    dir_up = or_close > midpoint  # dirección interna del ORB

    ventana = dia.between_time(OR_END, ENTRY_END)
    side = entry = entry_ts = None
    for ts, row in ventana.iterrows():
        if row["close"] > orb_high:
            side, entry, entry_ts = "BUY", float(row["close"]), ts
            break
        if row["close"] < orb_low:
            side, entry, entry_ts = "SELL", float(row["close"]), ts
            break
    if side is None:
        return None

    stop = orb_low if side == "BUY" else orb_high
    resto = dia.between_time(OR_END, EOD)
    resto = resto[resto.index > entry_ts]
    salida = None
    for _, row in resto.iterrows():
        if side == "BUY" and row["low"] <= stop:
            salida = stop
            break
        if side == "SELL" and row["high"] >= stop:
            salida = stop
            break
    if salida is None:
        salida = float(resto["close"].iloc[-1]) if len(resto) else entry

    pnl_pts = (salida - entry) if side == "BUY" else (entry - salida)
    aligned = (side == "BUY") == dir_up
    return {
        "fecha": dia.index[0].strftime("%Y-%m-%d"),
        "weekday": dia.index[0].weekday(),
        "side": side,
        "dir_up": dir_up,
        "aligned": aligned,
        "orb_range": round(orb_range, 1),
        "vol_rel": round(vol_rel, 2) if vol_rel is not None else None,
        "pnl_pts": round(pnl_pts, 2),
        "pnl_usd": round(pnl_pts * VALOR_PUNTO, 2),
        "ganadora": pnl_pts > 0,
    }


# Costo round-trip por contrato MNQ (comisión + slippage) — neto, no bruto.
COSTO_RT = 3.0


def metricas(trades: list[dict]) -> dict:
    n = len(trades)
    if n == 0:
        return {"n": 0, "wr": None, "pnl": 0.0, "avg": 0.0, "pf": None, "exp": 0.0}
    # PnL NETO de costos de transacción
    pnls = [t["pnl_usd"] - COSTO_RT for t in trades]
    wins = [x for x in pnls if x > 0]
    g = sum(wins)
    p = -sum(x for x in pnls if x <= 0)
    pnl = sum(pnls)
    return {
        "n": n,
        "wr": round(len(wins) / n * 100, 1),
        "pnl": round(pnl, 0),
        "avg": round(pnl / n, 1),
        "pf": round(g / p, 2) if p > 0 else None,
        "exp": round(pnl / n, 1),
    }


def simular_todos(verbose: bool = True) -> list[dict]:
    """Simula el ORB sobre todos los años Databento y devuelve la lista de trades.
    Reutilizable por scripts de validación (Monte Carlo, walk-forward, etc.).
    Calcula además `vol_rel` (volumen 1a hora vs media de las 20 sesiones previas)
    con una ventana rodante que persiste entre años (los CSV van ordenados)."""
    from collections import deque

    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    if verbose:
        print(f"Cargando {len(csvs)} años de datos 1m...")
    trades = []
    vols_previos: deque = deque(maxlen=VOL_REL_VENTANA)
    for csv in csvs:
        df = _cargar_1m_et(csv)
        for fecha, dia in df.groupby(df.index.date):
            if pd.Timestamp(fecha).weekday() >= 5:
                continue
            v1h = _vol_primera_hora(dia)
            vol_rel = None
            if v1h is not None and len(vols_previos) == VOL_REL_VENTANA:
                vol_rel = v1h / (sum(vols_previos) / len(vols_previos))
            t = simular_dia(dia, vol_rel=vol_rel)
            if t:
                trades.append(t)
            if v1h is not None:
                vols_previos.append(v1h)
        if verbose:
            print(f"  {Path(csv).name}: acumulados {len(trades)} trades ORB")
    return trades


def main():
    trades = simular_todos()
    print(f"\nTotal trades ORB simulados: {len(trades)}")

    variantes = {
        "Baseline (todos)": trades,
        "F1 dirección alineada": [t for t in trades if t["aligned"]],
        "F2 sin miércoles": [t for t in trades if t["weekday"] != 2],
        "F2 solo Lun/Vie": [t for t in trades if t["weekday"] in (0, 4)],
        "F1+F2 (alin. y sin miérc.)": [t for t in trades if t["aligned"] and t["weekday"] != 2],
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
    print(f"{'Día':<6}{'N':>6}{'WinRate':>9}{'PnL$':>11}{'Avg$':>8}{'PF':>7}")
    print("-" * 47)
    por_dia = {}
    for wd in range(5):
        sub = [t for t in trades if t["weekday"] == wd]
        m = metricas(sub)
        por_dia[DIAS[wd]] = m
        wr = f"{m['wr']:.1f}%" if m["wr"] is not None else "-"
        pf = f"{m['pf']:.2f}" if m["pf"] is not None else "-"
        print(f"{DIAS[wd]:<6}{m['n']:>6}{wr:>9}{m['pnl']:>+11,.0f}{m['avg']:>+8.1f}{pf:>7}")

    # ── Validación out-of-sample: ¿el patrón por día se sostiene? ──────────────
    print("\nRobustez del patrón por día — split temporal (PF):")
    print(f"{'Día':<6}{'Train 19-23 (N/PF)':>22}{'Test 24-26 (N/PF)':>22}")
    print("-" * 50)

    def _split(wd, ini, fin):
        return [t for t in trades if t["weekday"] == wd and ini <= t["fecha"][:4] <= fin]

    oos = {}
    for wd in range(5):
        mtr = metricas(_split(wd, "2019", "2023"))
        mte = metricas(_split(wd, "2024", "2026"))
        oos[DIAS[wd]] = {"train": mtr, "test": mte}
        tr = f"{mtr['n']}/{mtr['pf'] if mtr['pf'] is not None else '-'}"
        te = f"{mte['n']}/{mte['pf'] if mte['pf'] is not None else '-'}"
        print(f"{DIAS[wd]:<6}{tr:>22}{te:>22}")
    print("(PF>1 en AMBOS periodos = patrón robusto; si solo en uno = probable ruido)")

    out = BASE / "storage" / "backtest_orb_filtros.json"
    out.write_text(
        json.dumps(
            {
                "variantes": resultados,
                "por_dia": por_dia,
                "oos_por_dia": oos,
                "n_total": len(trades),
                "definicion": "ORB 09:30-11:00 ET, entrada 11:00-13:00, stop lado opuesto, "
                "salida 15:55 ET, MNQ $2/pt, min_range 50pts",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {out}")


if __name__ == "__main__":
    main()
