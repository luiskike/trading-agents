"""Backtest: ¿conviene "dejar correr a los ganadores"?

Motivado por el trade #76 (2026-06-12): un largo que, por un hueco de
monitoreo, cerró +1105pts en vez del take de +295pts. Eso fue un windfall
por azar, NO una estrategia. Pero deja una hipótesis legítima y testeable:
en NQ, ¿un trailing que deja correr al ganador bate a un take fijo corto?

Diseño — aislar el EFECTO DE LA SALIDA:
  * Mismas ENTRADAS para las tres políticas (largo cuando close cruza al alza
    la EMA50 en velas 1h). Cada señal se simula de forma independiente
    (trades solapados permitidos) para que la política de salida sea la única
    variable; el timing de entrada no contamina la comparación.
  * Tres SALIDAS, mismo stop inicial = entrada - K_STOP*ATR(14):
      A) Take fijo 1:1   -> take = entrada + K_STOP*ATR        (estilo actual)
      B) Take fijo 1:3   -> take = entrada + 3*K_STOP*ATR
      C) Trailing ATR    -> sin take; stop sube a max(prev, close-K_STOP*ATR)
  * Granularidad 1h, relleno intrabar conservador (dentro de una vela se
    evalúa primero el lado adverso/stop; no se infla el PnL).
  * $2/punto (MNQ), 1 contrato.

Uso:  venv/Scripts/python.exe training/backtest_let_winners_run.py
"""

import glob
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parent.parent
STORAGE = ROOT / "storage"
VALOR_PUNTO = 2.0  # MNQ $/punto/contrato
K_STOP = 1.5  # múltiplos de ATR para el stop
ATR_LEN = 14
EMA_LEN = 50
SALIDA_JSON = STORAGE / "backtest_let_winners_run.json"


def cargar_1h() -> pd.DataFrame:
    archivos = sorted(glob.glob(str(STORAGE / "nq_databento_*.csv")))
    if not archivos:
        raise SystemExit("No hay nq_databento_*.csv en storage/")
    print(f"Cargando {len(archivos)} CSV de Databento (1m)...")
    partes = []
    for a in archivos:
        df = pd.read_csv(a, usecols=["timestamp", "open", "high", "low", "close", "volume"])
        partes.append(df)
    raw = pd.concat(partes, ignore_index=True)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], utc=True)
    raw = raw.set_index("timestamp").sort_index()
    print(f"  1m crudas: {len(raw):,}")
    # Resample a 1h
    h = (
        raw.resample("1h")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna()
    )
    print(f"  velas 1h: {len(h):,}  ({h.index[0].date()} -> {h.index[-1].date()})")
    return h


def indicadores(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ema"] = df["close"].ewm(span=EMA_LEN, adjust=False).mean()
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - df["close"].shift()).abs(),
            (df["low"] - df["close"].shift()).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr"] = tr.ewm(span=ATR_LEN, adjust=False).mean()
    return df


def entradas(df: pd.DataFrame) -> list[int]:
    """Índices de barra donde el close cruza al alza la EMA50 (largo)."""
    arriba = df["close"] > df["ema"]
    cruce = arriba & (~arriba.shift(1).fillna(False))
    idx = np.where(cruce.values)[0]
    # exige ATR válido y al menos una barra futura
    return [i for i in idx if i >= EMA_LEN and not np.isnan(df["atr"].iloc[i]) and i < len(df) - 1]


def simular(df, i_entrada, politica):
    """Devuelve (pnl_pts, motivo, barras) para una señal larga."""
    o = df.iloc[i_entrada]
    entrada = float(o["close"])
    atr = float(o["atr"])
    stop = entrada - K_STOP * atr
    take = None
    if politica == "fijo_1_1":
        take = entrada + K_STOP * atr
    elif politica == "fijo_1_3":
        take = entrada + 3 * K_STOP * atr
    # trailing: take None

    high = df["high"].values
    low = df["low"].values
    close = df["close"].values
    atr_v = df["atr"].values
    n = len(df)

    for j in range(i_entrada + 1, n):
        # Conservador: dentro de la vela evaluamos primero el stop (adverso)
        if low[j] <= stop:
            return (stop - entrada, "stop", j - i_entrada)
        if take is not None and high[j] >= take:
            return (take - entrada, "take", j - i_entrada)
        if politica == "trailing":
            nuevo = close[j] - K_STOP * atr_v[j]
            if nuevo > stop:
                stop = nuevo
    # se acabó la serie: cierre a último close
    return (close[-1] - entrada, "fin_datos", n - 1 - i_entrada)


def metricas(pnls_pts) -> dict:
    usd = np.array(pnls_pts) * VALOR_PUNTO
    n = len(usd)
    wins = usd[usd > 0]
    losses = usd[usd < 0]
    sum_w = wins.sum()
    sum_l = abs(losses.sum())
    cum = np.cumsum(usd)
    peak = np.maximum.accumulate(cum)
    max_dd = float((peak - cum).max()) if n else 0.0
    return {
        "n_ops": int(n),
        "win_rate_pct": round(len(wins) / n * 100, 2) if n else 0,
        "profit_factor": round(sum_w / sum_l, 4) if sum_l else float("inf"),
        "pnl_total_usd": round(float(usd.sum()), 2),
        "expectativa_usd": round(float(usd.mean()), 2) if n else 0,
        "avg_win_usd": round(float(wins.mean()), 2) if len(wins) else 0,
        "avg_loss_usd": round(float(losses.mean()), 2) if len(losses) else 0,
        "max_drawdown_usd": round(max_dd, 2),
    }


def main():
    df = indicadores(cargar_1h())
    señales = entradas(df)
    print(f"Señales de entrada (cruce EMA50 al alza): {len(señales)}\n")

    politicas = {
        "A_take_fijo_1:1": "fijo_1_1",
        "B_take_fijo_1:3": "fijo_1_3",
        "C_trailing_ATR": "trailing",
    }
    resultados = {}
    detalle_barras = {}
    for nombre, pol in politicas.items():
        pnls = []
        barras = []
        for i in señales:
            p, motivo, b = simular(df, i, pol)
            pnls.append(p)
            barras.append(b)
        resultados[nombre] = metricas(pnls)
        detalle_barras[nombre] = round(float(np.mean(barras)), 1)

    # Tabla
    cols = [
        ("Política", 18),
        ("Ops", 6),
        ("Win%", 7),
        ("PF", 7),
        ("Expect$", 9),
        ("PnL$", 12),
        ("AvgWin", 9),
        ("AvgLoss", 9),
        ("DDmax$", 11),
        ("BarrasProm", 10),
    ]
    print("=" * 100)
    print("DEJAR CORRER GANADORES — NQ 1h, mismas entradas, distinta salida")
    print("=" * 100)
    print("  ".join(f"{c[0]:<{c[1]}}" for c in cols))
    print("  ".join("-" * c[1] for c in cols))
    for nombre, m in resultados.items():
        fila = [
            f"{nombre:<18}",
            f"{m['n_ops']:<6}",
            f"{m['win_rate_pct']:<7}",
            f"{m['profit_factor']:<7}",
            f"{m['expectativa_usd']:<9}",
            f"{m['pnl_total_usd']:<12}",
            f"{m['avg_win_usd']:<9}",
            f"{m['avg_loss_usd']:<9}",
            f"{m['max_drawdown_usd']:<11}",
            f"{detalle_barras[nombre]:<10}",
        ]
        print("  ".join(fila))
    print("=" * 100)

    salida = {
        "generado": datetime.now(UTC).isoformat(),
        "config": {
            "K_STOP": K_STOP,
            "ATR_LEN": ATR_LEN,
            "EMA_LEN": EMA_LEN,
            "valor_punto": VALOR_PUNTO,
            "timeframe": "1h",
            "entradas": "cruce EMA50 al alza (largo)",
            "n_senales": len(señales),
        },
        "resultados": resultados,
        "barras_promedio": detalle_barras,
    }
    SALIDA_JSON.write_text(json.dumps(salida, indent=2, ensure_ascii=False))
    print(f"\nGuardado: {SALIDA_JSON}")


if __name__ == "__main__":
    main()
