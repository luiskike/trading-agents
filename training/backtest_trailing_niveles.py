"""Backtest de los NIVELES de trailing del experimentador en vivo, pero hecho bien.

Motivación: el experimento en vivo (config.yaml → trailing_stop) decide el "nivel
óptimo" con n=2-3 ops por nivel, cada nivel en una ventana temporal distinta. Con una
desviación típica de PnL de ~$300/trade, el error estándar de la media a n=3 es ±$173:
ninguna diferencia entre niveles es distinguible del ruido, y la métrica
`ganancia_capturada_pct` está además rota para buckets perdedores. Conclusión: ese
experimento no puede responder la pregunta. Este backtest sí: aísla la SALIDA con
ENTRADAS IDÉNTICAS sobre 8 años, replicando la lógica REAL de ATLAS.

Lógica de salida replicada (idéntica a core/background_engine.py, largos):
  * stop inicial  = entrada - 1.5*ATR(14)
  * take fijo     = entrada + 1.5*ATR        (R:R 1:1, como en vivo)
  * break-even    : si la ganancia llega a +25 pts, stop -> entrada
  * trailing 50%  : si la ganancia llega a `nivel` pts, stop -> entrada + ganancia*0.5
                    (ratchet de un solo sentido; sube, nunca baja)
Entradas: cruce al alza de la EMA50 en velas 1h (mismas para todos los niveles).
Salida simulada sobre velas de 1 MINUTO para fidelidad intrabar del ratchet, con
relleno conservador (dentro de la vela se evalúa primero el stop adverso).

Uso:  venv/Scripts/python.exe training/backtest_trailing_niveles.py
"""

import glob
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

# Reutiliza el harness validado del backtest de salidas (mismas entradas/indicadores/métricas)
from training.backtest_let_winners_run import entradas, indicadores, metricas  # noqa: E402

ROOT = Path(__file__).parent.parent
STORAGE = ROOT / "storage"
SALIDA_JSON = STORAGE / "backtest_trailing_niveles.json"

VALOR_PUNTO = 2.0  # MNQ $/punto/contrato
K_STOP = 1.5  # múltiplos de ATR para stop y take (R:R 1:1, como ATLAS)
BREAK_EVEN_PTS = 25.0  # break-even al llegar a +25 pts (como en vivo)
MAX_BARS = 3000  # tope de velas 1m a simular por trade (~2 días); luego cierra a close
NIVELES = [25, 35, 50, 75, 100, 125, 150]  # mismos niveles que niveles_prueba


def cargar_1m_y_1h() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Carga el 1m crudo de Databento y devuelve (1m, 1h con indicadores)."""
    archivos = sorted(glob.glob(str(STORAGE / "nq_databento_*.csv")))
    if not archivos:
        raise SystemExit("No hay nq_databento_*.csv en storage/")
    print(f"Cargando {len(archivos)} CSV de Databento (1m)...")
    partes = [
        pd.read_csv(a, usecols=["timestamp", "open", "high", "low", "close", "volume"])
        for a in archivos
    ]
    raw = pd.concat(partes, ignore_index=True)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    raw = raw.set_index("timestamp").sort_index()
    print(f"  1m crudas: {len(raw):,}")
    h = (
        raw.resample("1h")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna()
    )
    h = indicadores(h)
    print(f"  velas 1h: {len(h):,}  ({h.index[0].date()} -> {h.index[-1].date()})")
    return raw, h


def simular_trade(entrada, atr, nivel, start, high, low, close):
    """Simula una entrada larga con la salida real de ATLAS sobre 1m desde `start`.
    Devuelve (pnl_pts, motivo, barras, max_fav_pts)."""
    stop = entrada - K_STOP * atr
    take = entrada + K_STOP * atr
    max_fav = 0.0
    n = len(close)
    fin = min(n, start + MAX_BARS)
    for j in range(start, fin):
        # Conservador: primero el lado adverso (stop) dentro de la vela
        if low[j] <= stop:
            return (stop - entrada, "stop", j - start, max_fav)
        if high[j] >= take:
            return (take - entrada, "take", j - start, max_fav)
        # Ratchets con el extremo favorable de esta vela (afectan velas futuras)
        g = high[j] - entrada
        if g > max_fav:
            max_fav = g
        if g >= BREAK_EVEN_PTS and stop < entrada:
            stop = entrada
        if g >= nivel:
            cand = entrada + g * 0.5
            if cand > stop:
                stop = cand
    return (close[fin - 1] - entrada, "fin_datos", fin - 1 - start, max_fav)


def main():
    raw, h = cargar_1m_y_1h()
    señales = entradas(h)
    print(f"Señales de entrada (cruce EMA50 al alza, 1h): {len(señales)}\n")

    # Arrays 1m para simulación rápida
    m_ts = raw.index.values  # datetime64[ns, UTC] -> comparamos con searchsorted
    m_high = raw["high"].to_numpy(dtype=float)
    m_low = raw["low"].to_numpy(dtype=float)
    m_close = raw["close"].to_numpy(dtype=float)

    # Para cada señal: precio de entrada (close 1h), ATR, e índice 1m de arranque
    h_ts = h.index.values
    h_close = h["close"].to_numpy(dtype=float)
    h_atr = h["atr"].to_numpy(dtype=float)
    una_hora = np.timedelta64(1, "h")
    entradas_info = []
    for i in señales:
        t_inicio_exit = h_ts[i] + una_hora  # empieza a salir en la hora siguiente
        start = int(np.searchsorted(m_ts, t_inicio_exit, side="left"))
        if start >= len(m_close):
            continue
        entradas_info.append((float(h_close[i]), float(h_atr[i]), start))
    print(f"Entradas simulables (con 1m posterior): {len(entradas_info)}\n")

    resultados = {}
    for nivel in NIVELES:
        pnls = []
        motivos = {"stop": 0, "take": 0, "fin_datos": 0}
        n_trailing_activado = 0
        for entrada, atr, start in entradas_info:
            pnl, motivo, _b, max_fav = simular_trade(
                entrada, atr, nivel, start, m_high, m_low, m_close
            )
            pnls.append(pnl)
            motivos[motivo] = motivos.get(motivo, 0) + 1
            if max_fav >= nivel:
                n_trailing_activado += 1
        met = metricas(pnls)
        met["motivos"] = motivos
        met["pct_trailing_activado"] = (
            round(100 * n_trailing_activado / len(pnls), 1) if pnls else 0
        )
        resultados[f"nivel_{nivel}"] = met

    # ── tabla comparativa ──
    print("=" * 92)
    print(
        f"{'Nivel':>6} | {'Ops':>5} | {'Win%':>6} | {'PF':>6} | "
        f"{'Exp $/op':>9} | {'PnL total':>11} | {'MaxDD $':>9} | {'trail%':>6}"
    )
    print("-" * 92)
    for nivel in NIVELES:
        d = resultados[f"nivel_{nivel}"]
        print(
            f"{nivel:>4}pt | {d['n_ops']:>5} | {d['win_rate_pct']:>5.1f}% | "
            f"{d['profit_factor']:>6.3f} | {d['expectativa_usd']:>+9.2f} | "
            f"{d['pnl_total_usd']:>+11.2f} | {d['max_drawdown_usd']:>9.0f} | "
            f"{d['pct_trailing_activado']:>5.1f}%"
        )
    print("=" * 92)

    # ── mejor por expectativa, con chequeo de potencia ──
    mejor = max(NIVELES, key=lambda nv: resultados[f"nivel_{nv}"]["expectativa_usd"])
    exps = [resultados[f"nivel_{nv}"]["expectativa_usd"] for nv in NIVELES]
    rango_exp = max(exps) - min(exps)
    n_ops = resultados[f"nivel_{NIVELES[0]}"]["n_ops"]
    print(
        f"\nMejor expectativa: nivel {mejor} pts "
        f"(${resultados[f'nivel_{mejor}']['expectativa_usd']:+.2f}/op sobre {n_ops} ops)."
    )
    print(
        f"Rango de expectativa entre niveles: ${rango_exp:.2f}/op. "
        "Compáralo con el error estándar (~$300/√n) antes de tratarlo como real."
    )

    SALIDA_JSON.write_text(
        json.dumps(
            {
                "generado": datetime.now(UTC).isoformat(),
                "entradas": len(entradas_info),
                "niveles": resultados,
                "mejor_expectativa_nivel": mejor,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {SALIDA_JSON}")


if __name__ == "__main__":
    main()
