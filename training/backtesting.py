import glob
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import pandas as pd
import pandas_ta as ta

from data.features import WINDOW_LSTM, calcular_features
from data.yfinance_loader import cargar_dataframe

RESULTS_PATH = Path(__file__).parent.parent / "storage" / "backtest_results.json"
MODEL_PATH = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
FUTURE_WIN = 1  # debe coincidir con train_lstm.py

TICK_SIZE = 0.25
TICK_VALUE = 0.50
N_CONTRATOS = 1

# Costos de transacción (2026-06-17): sin esto el PnL del backtest es BRUTO e
# irreal. MNQ: ~$1/lado comisión + ~1 tick slippage/lado. Restarlos puede tumbar
# un PF 1.09 cerca/bajo 1.0. Ver RAW/articulos/validacion-estado-proyecto-2026-06.
INCLUIR_COSTOS = True
COMISION_RT_USD = 2.00  # comisión round-trip por contrato
SLIPPAGE_TICKS = 1.0  # slippage por lado (×2 lados ×TICK_VALUE)


def _costo_trade(n_contratos: int) -> float:
    if not INCLUIR_COSTOS:
        return 0.0
    return (COMISION_RT_USD + SLIPPAGE_TICKS * 2 * TICK_VALUE) * n_contratos


# Umbrales para replicar SignalAgent
SCORE_TEC_MIN = 0.2
PROB_BUY_MIN = 0.55
PROB_SELL_MAX = 0.45

# Regimenes — replica de agents/regime_agent.py (solo la etiqueta, sin
# confianza/explicacion, que no se usan en el backtest)
REGIMEN_DEFAULT = "RANGO_LATERAL"

# Replica de RiskAgent.analizar(): riesgo_max = capital * 1%
CAPITAL = 10000.0

# Replica de regime_agent.REGIMENES[*]["ajuste_tamanio"] (2026-06-10)
AJUSTE_TAMANIO = {
    "ALTA_VOLATILIDAD": 0.5,
    "SOBREEXTENDIDO": 1.0,
    "TENDENCIA_ALCISTA_FUERTE": 0.5,
    "TENDENCIA_BAJISTA_FUERTE": 1.0,
    "RANGO_LATERAL": 1.0,
}


def _build_windows(vals):
    X = []
    for i in range(WINDOW_LSTM, len(vals)):
        X.append(vals[i - WINDOW_LSTM : i])
    return np.array(X, dtype=np.float32)


def _cargar_csvs_databento(csv_paths: list[str]) -> pd.DataFrame:
    """Carga uno o mas CSVs de Databento (1m), los concatena y resamplea a 1h
    (mismo criterio que train_lstm.py::_cargar_desde_csv, para que el modelo
    LSTM reciba el mismo tipo de vela con el que fue entrenado)."""
    dfs = []
    for p in csv_paths:
        ruta = Path(p)
        if not ruta.exists():
            print(f"  AVISO: no existe {p}, se omite")
            continue
        d = pd.read_csv(ruta)
        d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
        d = d.set_index("timestamp").sort_index()
        print(f"  {ruta.name}: {len(d):,} velas 1m")
        dfs.append(d)

    if not dfs:
        print("ERROR: no se pudo cargar ningun CSV.")
        sys.exit(1)

    df = pd.concat(dfs).sort_index()
    df = df[~df.index.duplicated(keep="first")]
    print(f"  Total velas 1m combinadas: {len(df):,}")

    df_1h = (
        df.resample("1h")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna()
    )
    df_1h = df_1h[df_1h["volume"] > 0]
    print(
        f"  Velas 1h tras resample: {len(df_1h):,} "
        f"({df_1h.index[0].date()} -> {df_1h.index[-1].date()})"
    )
    return df_1h


def _clasificar_regimenes(close, rsi14, sma20, sma50, atr14, atr_avg20, cambio_3h) -> pd.Series:
    """Replica vectorizada de RegimeAgent.analizar() — solo la etiqueta de
    regimen (la confianza/explicacion no se usan para agrupar el backtest).
    El "else" del agente original (mixto) tambien etiqueta RANGO_LATERAL,
    igual que el caso explicito de baja volatilidad — por eso ambos colapsan
    en el mismo default aqui."""
    regimen = pd.Series(REGIMEN_DEFAULT, index=close.index)

    alta_vol = (atr_avg20 > 0) & (atr14 > 2.0 * atr_avg20)
    sobre = (~alta_vol) & ((rsi14 > 70) | (rsi14 < 30))
    alcista = (
        (~alta_vol)
        & (~sobre)
        & (close > sma20)
        & (sma20 > sma50)
        & (rsi14 > 50)
        & (rsi14 < 75)
        & (cambio_3h > 0.5)
    )
    bajista = (
        (~alta_vol)
        & (~sobre)
        & (close < sma20)
        & (sma20 < sma50)
        & (rsi14 > 25)
        & (rsi14 < 50)
        & (cambio_3h < -0.5)
    )

    regimen[alta_vol] = "ALTA_VOLATILIDAD"
    regimen[sobre] = "SOBREEXTENDIDO"
    regimen[alcista] = "TENDENCIA_ALCISTA_FUERTE"
    regimen[bajista] = "TENDENCIA_BAJISTA_FUERTE"
    return regimen


def _preparar_dataframe(df_1h: pd.DataFrame):
    """Calcula features para el LSTM + indicadores auxiliares (score tecnico,
    ATR, EMAs, regimen de mercado) precalculados de forma vectorizada sobre
    toda la serie — evita recalcular indicadores en cada iteracion del loop
    de simulacion (necesario para que 8 anios de datos terminen en minutos,
    no horas)."""
    feats = calcular_features(df_1h)
    valid_idx = feats.dropna().index
    feats_clean = feats.loc[valid_idx]
    df_clean = df_1h.loc[valid_idx].copy()

    close, high, low = df_clean["close"], df_clean["high"], df_clean["low"]

    rsi14 = ta.rsi(close, length=14)
    macd_raw = ta.macd(close, fast=12, slow=26, signal=9)
    macd_line = macd_raw["MACD_12_26_9"]
    sma20 = ta.sma(close, length=20)
    sma50 = ta.sma(close, length=50)
    atr14 = ta.atr(high, low, close, length=14)
    atr_avg20 = atr14.rolling(20).mean()
    cambio_3h = (close - close.shift(3)) / close.shift(3) * 100

    # Score tecnico — replica de _score_tecnico (TechnicalAgent simplificado)
    score_tec = pd.Series(0.0, index=df_clean.index)
    score_tec += np.where(rsi14 > 60, 0.15, np.where(rsi14 < 40, -0.15, 0.0))
    score_tec += np.clip((macd_line / 50).fillna(0.0), -0.3, 0.3)
    score_tec += np.where(sma20 > sma50, 0.1, -0.1)

    df_clean["score_tec"] = score_tec
    df_clean["atr14"] = atr14.fillna(20.0)
    df_clean["ema9"] = close.ewm(span=9, adjust=False).mean()
    df_clean["ema21"] = close.ewm(span=21, adjust=False).mean()
    df_clean["regimen"] = _clasificar_regimenes(
        close, rsi14, sma20, sma50, atr14, atr_avg20, cambio_3h
    )

    return feats_clean, df_clean


def run_backtest(
    simetrico: bool = True,
    csv_paths: list[str] | None = None,
    nombre: str = "",
    position_sizing: bool = False,
):
    """
    simetrico=True  → logica de salidas ACTUAL (fix 2026-06-08): el cierre por
                      cambio de tendencia se evalua con abs(ganancia_pts) > 15,
                      es decir tambien puede cortar operaciones que van perdiendo.
    simetrico=False → logica VIEJA (pre-fix): solo recortaba ganadoras con
                      ganancia_pts > 30; las perdedoras corrian hasta el stop.

    csv_paths=None  → carga el ultimo anio de velas horarias desde SQLite
                      (comportamiento original, ~2024-2026).
    csv_paths=[...] → carga uno o mas CSVs Databento 1m, resampleados a 1h
                      (permite backtests multi-anio, ej. 2019-2026).

    position_sizing=False → tamano fijo N_CONTRATOS=1 (comportamiento original).
    position_sizing=True  → replica RiskAgent.analizar() (tamano = riesgo_max /
                      (stop_ticks * valor_tick), riesgo_max = 1% del capital) y
                      aplica el ajuste por regimen (AJUSTE_TAMANIO, agregado
                      2026-06-10) sobre ese tamano.
    """
    print("=" * 55)
    titulo = nombre or ("ultimo anio (SQLite)" if csv_paths is None else "extendido (Databento)")
    print(
        f"BACKTESTING — NQ Futures [{titulo}] "
        f"[{'simetrico (post-fix)' if simetrico else 'asimetrico (pre-fix)'}]"
    )
    print("=" * 55)

    # ── Cargar datos ─────────────────────────────────────────────────────────
    if csv_paths is not None:
        print("\nCargando CSVs Databento...")
        df = _cargar_csvs_databento(csv_paths)
        periodo_str = f"{df.index[0].date()} -> {df.index[-1].date()}"
    else:
        print("\nCargando velas horarias (SQLite)...")
        df = cargar_dataframe(12000, interval="1h")
        print(f"  Total velas cargadas: {len(df)}")
        cutoff = df.index[-1] - timedelta(days=365)
        df = df[df.index >= cutoff]
        print(f"  Velas del ultimo anio: {len(df)}")
        periodo_str = f"ultimo anio ({cutoff.date()} -> {df.index[-1].date()})"

    if len(df) < WINDOW_LSTM + 50:
        print("  ERROR: Datos insuficientes para backtest.")
        return

    # ── Features + indicadores precalculados ──────────────────────────────────
    print("\nCalculando features, indicadores y regimenes de mercado...")
    feats_clean, df_clean = _preparar_dataframe(df)

    vals = feats_clean.values.astype(np.float32)
    windows = _build_windows(vals)

    # ── Predicciones LSTM ──────────────────────────────────────────────────────
    print("\nCalculando predicciones LSTM...")
    try:
        import tensorflow as tf

        model = tf.keras.models.load_model(str(MODEL_PATH))
        probs = model.predict(windows, verbose=0).flatten()
    except Exception as exc:
        print(f"  ADVERTENCIA: No se pudo cargar el modelo LSTM: {exc}")
        print("  Usando probabilidad neutra (0.5) para todas las velas.")
        probs = np.full(len(windows), 0.5, dtype=np.float32)

    df_pred = df_clean.iloc[WINDOW_LSTM:].copy()
    df_pred["prob_subida"] = probs

    # ── Simulacion de operaciones ─────────────────────────────────────────────
    print("\nSimulando operaciones...")

    trades_sim = []
    rows_list = list(df_pred.iterrows())  # construir una sola vez (O(n) no O(n^2))
    last_trade_end_i = -1  # indice donde cerro el ultimo trade

    for i, (ts, row) in enumerate(rows_list):
        if i <= last_trade_end_i:
            continue  # todavia dentro del trade anterior

        score_tec = float(row["score_tec"])
        prob = float(row["prob_subida"])
        precio_actual = float(row["close"])
        atr = float(row["atr14"])
        regimen = str(row["regimen"])

        stop_pts = 2 * atr
        take_pts = 3 * atr

        direccion = None
        if score_tec > SCORE_TEC_MIN and prob > PROB_BUY_MIN:
            direccion = "BUY"
        elif score_tec < -SCORE_TEC_MIN and prob < PROB_SELL_MAX:
            direccion = "SELL"

        if direccion is None:
            continue

        # Simular el resultado vela a vela — replica check_open_trades:
        # stop/take, trailing stop, y cierre por cambio de tendencia 1h. Los
        # demas cierres inteligentes (Obsidian, correlacion, volumen) dependen
        # de conocimiento/series que no existian en ese momento historico y no
        # se pueden recalcular fielmente — se omiten deliberadamente.
        stop_loss = precio_actual - stop_pts if direccion == "BUY" else precio_actual + stop_pts
        take_profit = precio_actual + take_pts if direccion == "BUY" else precio_actual - take_pts
        stop_actual = stop_loss

        pnl_pts = 0.0
        resultado = "sin_cierre"
        j = i + 1

        while j < len(rows_list) and j < i + 24:
            ts_j, futura = rows_list[j]
            h, l, c = float(futura["high"]), float(futura["low"]), float(futura["close"])

            if direccion == "BUY":
                ganancia_pts = c - precio_actual
                if l <= stop_actual:
                    pnl_pts, resultado = stop_actual - precio_actual, "stop"
                    break
                if h >= take_profit:
                    pnl_pts, resultado = take_pts, "take"
                    break
            else:
                ganancia_pts = precio_actual - c
                if h >= stop_actual:
                    pnl_pts, resultado = precio_actual - stop_actual, "stop"
                    break
                if l <= take_profit:
                    pnl_pts, resultado = take_pts, "take"
                    break

            # Trailing stop — replica umbral default (100 pts) de TrailingExperimentador
            if ganancia_pts >= 100:
                if direccion == "BUY":
                    stop_actual = max(stop_actual, precio_actual + ganancia_pts * 0.5)
                else:
                    stop_actual = min(stop_actual, precio_actual - ganancia_pts * 0.5)

            # Cierre por cambio de tendencia 1h — el "gate" es justo lo que
            # cambio en el fix de 2026-06-08: antes solo recortaba ganadoras
            # (>30 pts), ahora tambien puede cortar perdedoras temprano
            # (|resultado|>15 pts)
            gate = (abs(ganancia_pts) > 15) if simetrico else (ganancia_pts > 30)
            if gate:
                e9, e21 = float(df_clean["ema9"].loc[ts_j]), float(df_clean["ema21"].loc[ts_j])
                if e21 != 0:
                    diff_pct = (e9 - e21) / e21
                    tend = (
                        "NEUTRAL"
                        if abs(diff_pct) < 0.001
                        else ("ALCISTA" if diff_pct > 0 else "BAJISTA")
                    )
                else:
                    tend = "NEUTRAL"
                if (direccion == "BUY" and tend == "BAJISTA") or (
                    direccion == "SELL" and tend == "ALCISTA"
                ):
                    pnl_pts, resultado = ganancia_pts, "cambio_tendencia"
                    break

            j += 1

        if resultado == "sin_cierre":
            continue

        ganadora = pnl_pts > 0
        last_trade_end_i = j  # no abrir nuevo trade hasta despues de este indice

        if position_sizing:
            riesgo_max = CAPITAL * 0.01
            stop_ticks = stop_pts / TICK_SIZE
            tamano = max(1, round(riesgo_max / (stop_ticks * TICK_VALUE)))
            ajuste = AJUSTE_TAMANIO.get(regimen, 1.0)
            n_contratos = max(1, round(tamano * ajuste))
        else:
            n_contratos = N_CONTRATOS

        pnl_bruto = (pnl_pts / TICK_SIZE) * TICK_VALUE * n_contratos
        costo = _costo_trade(n_contratos)
        pnl_usd = round(pnl_bruto - costo, 2)
        ganadora = pnl_usd > 0  # ganadora NETA de costos
        trades_sim.append(
            {
                "timestamp": ts.isoformat(),
                "anio": ts.year,
                "regimen": regimen,
                "direccion": direccion,
                "entrada": round(precio_actual, 2),
                "score_tec": round(score_tec, 4),
                "prob": round(prob, 4),
                "pnl_pts": round(pnl_pts, 2),
                "pnl_usd": pnl_usd,
                "pnl_bruto": round(pnl_bruto, 2),
                "costo": round(costo, 2),
                "n_contratos": n_contratos,
                "resultado": resultado,
                "ganadora": ganadora,
            }
        )

    # ── Estadisticas finales ──────────────────────────────────────────────────
    print(f"\n{'=' * 55}")
    n_ops = len(trades_sim)
    if n_ops == 0:
        print("  No se generaron senales en el periodo analizado.")
        stats = {"n_ops": 0}
    else:
        wins = [t for t in trades_sim if t["ganadora"]]
        losses = [t for t in trades_sim if not t["ganadora"]]
        win_rate = len(wins) / n_ops * 100
        pnl_total = sum(t["pnl_usd"] for t in trades_sim)
        sum_wins_usd = sum(t["pnl_usd"] for t in wins)
        sum_loss_usd = abs(sum(t["pnl_usd"] for t in losses))
        pf = (sum_wins_usd / sum_loss_usd) if sum_loss_usd > 0 else float("inf")
        avg_win = (sum_wins_usd / len(wins)) if wins else 0.0
        avg_loss = (sum_loss_usd / len(losses)) if losses else 0.0
        ratio_wl = (avg_loss / avg_win) if avg_win > 0 else float("inf")

        # Drawdown maximo
        cum = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in trades_sim:
            cum += t["pnl_usd"]
            if cum > peak:
                peak = cum
            dd = peak - cum
            if dd > max_dd:
                max_dd = dd

        print(f"  Operaciones simuladas : {n_ops}")
        print(f"  Ganadoras             : {len(wins)} | Perdedoras: {len(losses)}")
        print(f"  Win rate              : {win_rate:.1f}%")
        print(
            f"  Profit factor         : {pf:.2f}"
            if pf != float("inf")
            else "  Profit factor         : inf"
        )
        print(
            f"  Avg win / Avg loss    : ${avg_win:,.2f} / ${avg_loss:,.2f} (ratio {ratio_wl:.2f}x)"
            if avg_win > 0
            else "  Avg win / Avg loss    : -"
        )
        print(f"  PnL total simulado    : ${pnl_total:+,.2f}")
        print(f"  Drawdown maximo       : ${max_dd:,.2f}")

        # ── Desglose por regimen de mercado ───────────────────────────────────
        por_regimen = {}
        for t in trades_sim:
            r = por_regimen.setdefault(t["regimen"], {"n": 0, "wins": 0, "pnl": 0.0})
            r["n"] += 1
            r["wins"] += int(t["ganadora"])
            r["pnl"] += t["pnl_usd"]
        print("\n  Por regimen de mercado:")
        print(f"  {'Regimen':<26}{'Ops':>6}{'WinRate':>10}{'PnL':>14}")
        for r, d in sorted(por_regimen.items(), key=lambda kv: -kv[1]["n"]):
            wr = d["wins"] / d["n"] * 100
            print(f"  {r:<26}{d['n']:>6}{wr:>9.1f}%{d['pnl']:>+14,.2f}")
            d["win_rate_pct"] = round(wr, 2)
            d["pnl"] = round(d["pnl"], 2)

        # ── Desglose por anio ──────────────────────────────────────────────────
        por_anio = {}
        for t in trades_sim:
            a = por_anio.setdefault(t["anio"], {"n": 0, "wins": 0, "pnl": 0.0})
            a["n"] += 1
            a["wins"] += int(t["ganadora"])
            a["pnl"] += t["pnl_usd"]
        print("\n  Por anio:")
        print(f"  {'Anio':<8}{'Ops':>6}{'WinRate':>10}{'PnL':>14}")
        for a, d in sorted(por_anio.items()):
            wr = d["wins"] / d["n"] * 100
            print(f"  {a:<8}{d['n']:>6}{wr:>9.1f}%{d['pnl']:>+14,.2f}")
            d["win_rate_pct"] = round(wr, 2)
            d["pnl"] = round(d["pnl"], 2)

        print(f"{'=' * 55}\n")

        stats = {
            "n_ops": n_ops,
            "ganadoras": len(wins),
            "perdedoras": len(losses),
            "win_rate_pct": round(win_rate, 2),
            "profit_factor": round(pf, 4) if pf != float("inf") else None,
            "avg_win_usd": round(avg_win, 2),
            "avg_loss_usd": round(avg_loss, 2),
            "ratio_loss_win": round(ratio_wl, 4) if ratio_wl != float("inf") else None,
            "pnl_total_usd": round(pnl_total, 2),
            "max_drawdown_usd": round(max_dd, 2),
            "por_regimen": por_regimen,
            "por_anio": por_anio,
        }

    resultado_final = {
        "generado": datetime.utcnow().isoformat(),
        "periodo": periodo_str,
        "stats": stats,
        "trades": trades_sim,
    }

    RESULTS_PATH.parent.mkdir(exist_ok=True)
    sufijo = (
        nombre.lower().replace(" ", "_") if nombre else ("simetrico" if simetrico else "asimetrico")
    )
    out_path = RESULTS_PATH.with_name(f"{RESULTS_PATH.stem}_{sufijo}.json")
    with open(out_path, "w") as f:
        json.dump(resultado_final, f, indent=2)
    print(f"Resultados guardados en: {out_path}")
    return resultado_final


def comparar_fix_salidas():
    """Corre el backtest con la logica de salidas VIEJA (asimetrica — el bug que
    hacia avg_loss ~ 3x avg_win) y la NUEVA (simetrica, fix 2026-06-08) sobre los
    mismos datos historicos, para medir el impacto real del cambio antes de
    confiar en el semanas en produccion."""
    print("\n" + "#" * 55)
    print("# COMPARACION: cierre por tendencia — antes vs despues del fix")
    print("#" * 55)
    antes = run_backtest(simetrico=False)
    despues = run_backtest(simetrico=True)

    sa, sd = antes["stats"], despues["stats"]
    print("\n" + "=" * 55)
    print("RESUMEN COMPARATIVO")
    print("=" * 55)
    print(f"{'Metrica':<22}{'Antes (asimetrico)':>18}{'Despues (simetrico)':>20}")
    print("-" * 60)
    for label, key, fmt in [
        ("Operaciones", "n_ops", "{:.0f}"),
        ("Win rate %", "win_rate_pct", "{:.1f}"),
        ("Profit factor", "profit_factor", "{:.2f}"),
        ("Avg win $", "avg_win_usd", "{:.2f}"),
        ("Avg loss $", "avg_loss_usd", "{:.2f}"),
        ("Ratio loss/win", "ratio_loss_win", "{:.2f}"),
        ("PnL total $", "pnl_total_usd", "{:+.2f}"),
        ("Drawdown max $", "max_drawdown_usd", "{:.2f}"),
    ]:
        va, vd = sa.get(key), sd.get(key)
        sva = fmt.format(va) if va is not None else "-"
        svd = fmt.format(vd) if vd is not None else "-"
        print(f"{label:<22}{sva:>18}{svd:>20}")
    print("=" * 60 + "\n")
    return antes, despues


def comparar_position_sizing(csv_paths: list[str] | None = None, nombre: str = ""):
    """Corre el backtest con tamano fijo (N_CONTRATOS=1) vs con position sizing
    dinamico (RiskAgent + ajuste por regimen, agregado 2026-06-10), sobre los
    mismos datos, para medir el impacto del cambio antes de seguir acumulando
    semanas de operacion en vivo."""
    print("\n" + "#" * 55)
    print("# COMPARACION: tamano fijo vs position sizing por regimen")
    print("#" * 55)
    fijo = run_backtest(
        simetrico=True,
        csv_paths=csv_paths,
        nombre=(nombre + "_fijo") if nombre else "fijo",
        position_sizing=False,
    )
    dinamico = run_backtest(
        simetrico=True,
        csv_paths=csv_paths,
        nombre=(nombre + "_dinamico") if nombre else "dinamico",
        position_sizing=True,
    )

    sf, sd = fijo["stats"], dinamico["stats"]
    print("\n" + "=" * 60)
    print("RESUMEN COMPARATIVO")
    print("=" * 60)
    print(f"{'Metrica':<22}{'Tamano fijo (1)':>18}{'Sizing dinamico':>20}")
    print("-" * 60)
    for label, key, fmt in [
        ("Operaciones", "n_ops", "{:.0f}"),
        ("Win rate %", "win_rate_pct", "{:.1f}"),
        ("Profit factor", "profit_factor", "{:.2f}"),
        ("Avg win $", "avg_win_usd", "{:.2f}"),
        ("Avg loss $", "avg_loss_usd", "{:.2f}"),
        ("PnL total $", "pnl_total_usd", "{:+.2f}"),
        ("Drawdown max $", "max_drawdown_usd", "{:.2f}"),
    ]:
        vf, vd = sf.get(key), sd.get(key)
        svf = fmt.format(vf) if vf is not None else "-"
        svd = fmt.format(vd) if vd is not None else "-"
        print(f"{label:<22}{svf:>18}{svd:>20}")
    print("=" * 60 + "\n")
    return fijo, dinamico


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Backtesting del pipeline ATLAS")
    parser.add_argument(
        "--csv", nargs="+", default=None, help="CSVs Databento 1m a usar (resampleados a 1h)"
    )
    parser.add_argument(
        "--todos-los-anios",
        action="store_true",
        help="usa storage/nq_databento_*.csv (todos los anios disponibles)",
    )
    parser.add_argument(
        "--position-sizing",
        action="store_true",
        help="aplica el sizing dinamico por regimen (RiskAgent + ajuste_tamanio)",
    )
    parser.add_argument(
        "--comparar-sizing",
        action="store_true",
        help="compara tamano fijo vs sizing dinamico sobre los mismos datos",
    )
    args = parser.parse_args()

    if args.todos_los_anios:
        csvs = sorted(
            glob.glob(str(Path(__file__).parent.parent / "storage" / "nq_databento_*.csv"))
        )
        if args.comparar_sizing:
            comparar_position_sizing(csv_paths=csvs, nombre="extendido_2019_2026")
        else:
            run_backtest(
                simetrico=True,
                csv_paths=csvs,
                nombre="extendido_2019_2026",
                position_sizing=args.position_sizing,
            )
    elif args.csv:
        if args.comparar_sizing:
            comparar_position_sizing(csv_paths=args.csv, nombre="extendido")
        else:
            run_backtest(
                simetrico=True,
                csv_paths=args.csv,
                nombre="extendido",
                position_sizing=args.position_sizing,
            )
    else:
        comparar_fix_salidas()
