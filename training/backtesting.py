import sys
import json
from pathlib import Path
from datetime import datetime, timedelta
sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np

from data.yfinance_loader import cargar_dataframe
from data.features import calcular_features, WINDOW_LSTM, FEATURE_COLS

RESULTS_PATH  = Path(__file__).parent.parent / "storage" / "backtest_results.json"
MODEL_PATH    = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
FUTURE_WIN    = 1  # debe coincidir con train_lstm.py

TICK_SIZE     = 0.25
TICK_VALUE    = 0.50
N_CONTRATOS   = 1

# Umbrales para replicar SignalAgent
SCORE_TEC_MIN = 0.2
PROB_BUY_MIN  = 0.55
PROB_SELL_MAX = 0.45


def _build_windows(vals):
    X = []
    for i in range(WINDOW_LSTM, len(vals)):
        X.append(vals[i - WINDOW_LSTM:i])
    return np.array(X, dtype=np.float32)


def _score_tecnico(window_df) -> float:
    """Replica simplificada del TechnicalAgent usando últimas velas."""
    try:
        import pandas_ta as ta
        close = window_df["close"]
        rsi   = ta.rsi(close, length=14).iloc[-1]
        macd  = ta.macd(close, fast=12, slow=26, signal=9)["MACD_12_26_9"].iloc[-1]
        sma20 = ta.sma(close, length=20).iloc[-1]
        sma50 = ta.sma(close, length=50).iloc[-1]

        score = 0.0
        if not np.isnan(rsi):
            if rsi > 60:
                score += 0.15
            elif rsi < 40:
                score -= 0.15
        if not np.isnan(macd):
            score += np.clip(macd / 50, -0.3, 0.3)
        if not (np.isnan(sma20) or np.isnan(sma50)):
            score += 0.1 if sma20 > sma50 else -0.1
        return float(score)
    except Exception:
        return 0.0


def _tendencia_en(ts, ema9, ema21) -> str:
    """Replica TendenciaAgent._classify (EMA9 vs EMA21) — único cierre
    inteligente recalculable fielmente solo con OHLCV histórico."""
    e9, e21 = float(ema9.loc[ts]), float(ema21.loc[ts])
    if e21 == 0:
        return "NEUTRAL"
    diff_pct = (e9 - e21) / e21
    if abs(diff_pct) < 0.001:
        return "NEUTRAL"
    return "ALCISTA" if diff_pct > 0 else "BAJISTA"


def run_backtest(simetrico: bool = True):
    """
    simetrico=True  → lógica de salidas ACTUAL (fix 2026-06-08): el cierre por
                      cambio de tendencia se evalúa con abs(ganancia_pts) > 15,
                      es decir también puede cortar operaciones que van perdiendo.
    simetrico=False → lógica VIEJA (pre-fix): solo recortaba ganadoras con
                      ganancia_pts > 30; las perdedoras corrían hasta el stop.
    Permite comparar el impacto real del fix contra datos históricos.
    """
    print("=" * 55)
    print(f"BACKTESTING — NQ Futures (último año, datos horarios) "
          f"[{'simétrico (post-fix)' if simetrico else 'asimétrico (pre-fix)'}]")
    print("=" * 55)

    # ── Cargar datos ─────────────────────────────────────────────────────────
    print("\nCargando velas horarias...")
    df = cargar_dataframe(12000, interval="1h")
    print(f"  Total velas cargadas: {len(df)}")

    # Filtrar último año
    cutoff = df.index[-1] - timedelta(days=365)
    df = df[df.index >= cutoff]
    print(f"  Velas del último año: {len(df)}")

    if len(df) < WINDOW_LSTM + 50:
        print("  ERROR: Datos insuficientes para backtest.")
        return

    # ── Features + predicciones LSTM ─────────────────────────────────────────
    print("\nCalculando features y predicciones LSTM...")
    feats = calcular_features(df)
    valid_idx = feats.dropna().index
    feats_clean = feats.loc[valid_idx]
    df_clean    = df.loc[valid_idx]

    vals = feats_clean.values.astype(np.float32)
    windows = _build_windows(vals)

    # EMA9/21 sobre todo el histórico — para replicar TendenciaAgent (tendencia_1h)
    ema9  = df_clean["close"].ewm(span=9,  adjust=False).mean()
    ema21 = df_clean["close"].ewm(span=21, adjust=False).mean()

    # Cargar modelo
    try:
        import tensorflow as tf
        model = tf.keras.models.load_model(str(MODEL_PATH))
        probs = model.predict(windows, verbose=0).flatten()
    except Exception as exc:
        print(f"  ADVERTENCIA: No se pudo cargar el modelo LSTM: {exc}")
        print("  Usando probabilidad neutra (0.5) para todas las velas.")
        probs = np.full(len(windows), 0.5, dtype=np.float32)

    # El índice de predicciones corresponde a las filas desde WINDOW_LSTM en adelante
    pred_index = df_clean.index[WINDOW_LSTM:]
    df_pred    = df_clean.iloc[WINDOW_LSTM:].copy()
    df_pred["prob_subida"] = probs

    # ── Simulación de operaciones ─────────────────────────────────────────────
    print("\nSimulando operaciones...")

    trades_sim = []
    rows_list = list(df_pred.iterrows())  # construir una sola vez (O(n) no O(n²))
    last_trade_end_i = -1  # índice donde cerró el último trade

    for i, (ts, row) in enumerate(rows_list):
        if i <= last_trade_end_i:
            continue  # todavía dentro del trade anterior

        # Ventana para score técnico
        loc = df_clean.index.get_loc(ts)
        if loc < 60:
            continue
        ventana_df = df_clean.iloc[loc - 60: loc + 1]
        score_tec  = _score_tecnico(ventana_df)

        prob = float(row["prob_subida"])
        precio_actual = float(row["close"])

        # Replicar RiskAgent simplificado
        try:
            import pandas_ta as ta
            atr_s = ta.atr(ventana_df["high"], ventana_df["low"], ventana_df["close"], 14)
            atr   = float(atr_s.iloc[-1]) if not np.isnan(atr_s.iloc[-1]) else 20.0
        except Exception:
            atr = 20.0

        stop_pts  = 2 * atr
        take_pts  = 3 * atr

        direccion = None
        if score_tec > SCORE_TEC_MIN and prob > PROB_BUY_MIN:
            direccion = "BUY"
        elif score_tec < -SCORE_TEC_MIN and prob < PROB_SELL_MAX:
            direccion = "SELL"

        if direccion is None:
            continue

        # Simular el resultado vela a vela — replica check_open_trades:
        # stop/take, trailing stop, y cierre por cambio de tendencia 1h. Los
        # demás cierres inteligentes (Obsidian, correlación, volumen) dependen
        # de conocimiento/series que no existían en ese momento histórico y no
        # se pueden recalcular fielmente — se omiten deliberadamente.
        stop_loss   = precio_actual - stop_pts if direccion == "BUY" else precio_actual + stop_pts
        take_profit = precio_actual + take_pts if direccion == "BUY" else precio_actual - take_pts
        stop_actual = stop_loss

        pnl_pts   = 0.0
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
            # cambió en el fix de hoy: antes solo recortaba ganadoras (>30 pts),
            # ahora también puede cortar perdedoras temprano (|resultado|>15 pts)
            gate = (abs(ganancia_pts) > 15) if simetrico else (ganancia_pts > 30)
            if gate:
                tend = _tendencia_en(ts_j, ema9, ema21)
                if (direccion == "BUY"  and tend == "BAJISTA") or \
                   (direccion == "SELL" and tend == "ALCISTA"):
                    pnl_pts, resultado = ganancia_pts, "cambio_tendencia"
                    break

            j += 1

        if resultado == "sin_cierre":
            continue

        ganadora = pnl_pts > 0
        last_trade_end_i = j  # no abrir nuevo trade hasta después de este índice

        pnl_usd = round((pnl_pts / TICK_SIZE) * TICK_VALUE * N_CONTRATOS, 2)
        trades_sim.append({
            "timestamp":  ts.isoformat(),
            "direccion":  direccion,
            "entrada":    round(precio_actual, 2),
            "score_tec":  round(score_tec, 4),
            "prob":       round(prob, 4),
            "pnl_pts":    round(pnl_pts, 2),
            "pnl_usd":    pnl_usd,
            "resultado":  resultado,
            "ganadora":   ganadora,
        })

    # ── Estadísticas finales ──────────────────────────────────────────────────
    print(f"\n{'='*55}")
    n_ops = len(trades_sim)
    if n_ops == 0:
        print("  No se generaron señales en el período analizado.")
        stats = {"n_ops": 0}
    else:
        wins         = [t for t in trades_sim if t["ganadora"]]
        losses       = [t for t in trades_sim if not t["ganadora"]]
        win_rate     = len(wins) / n_ops * 100
        pnl_total    = sum(t["pnl_usd"] for t in trades_sim)
        sum_wins_usd = sum(t["pnl_usd"] for t in wins)
        sum_loss_usd = abs(sum(t["pnl_usd"] for t in losses))
        pf           = (sum_wins_usd / sum_loss_usd) if sum_loss_usd > 0 else float("inf")
        avg_win      = (sum_wins_usd / len(wins)) if wins else 0.0
        avg_loss     = (sum_loss_usd / len(losses)) if losses else 0.0
        ratio_wl     = (avg_loss / avg_win) if avg_win > 0 else float("inf")

        # Drawdown máximo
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
        print(f"  Profit factor         : {pf:.2f}" if pf != float("inf") else f"  Profit factor         : ∞")
        print(f"  Avg win / Avg loss    : ${avg_win:,.2f} / ${avg_loss:,.2f} "
              f"(ratio {ratio_wl:.2f}x)" if avg_win > 0 else "  Avg win / Avg loss    : —")
        print(f"  PnL total simulado    : ${pnl_total:+,.2f}")
        print(f"  Drawdown máximo       : ${max_dd:,.2f}")
        print(f"{'='*55}\n")

        stats = {
            "n_ops":         n_ops,
            "ganadoras":     len(wins),
            "perdedoras":    len(losses),
            "win_rate_pct":  round(win_rate, 2),
            "profit_factor": round(pf, 4) if pf != float("inf") else None,
            "avg_win_usd":   round(avg_win, 2),
            "avg_loss_usd":  round(avg_loss, 2),
            "ratio_loss_win": round(ratio_wl, 4) if ratio_wl != float("inf") else None,
            "pnl_total_usd": round(pnl_total, 2),
            "max_drawdown_usd": round(max_dd, 2),
        }

    resultado_final = {
        "generado":  datetime.utcnow().isoformat(),
        "periodo":   f"último año ({cutoff.date()} → {df.index[-1].date()})",
        "stats":     stats,
        "trades":    trades_sim,
    }

    RESULTS_PATH.parent.mkdir(exist_ok=True)
    sufijo = "simetrico" if simetrico else "asimetrico"
    out_path = RESULTS_PATH.with_name(f"{RESULTS_PATH.stem}_{sufijo}.json")
    with open(out_path, "w") as f:
        json.dump(resultado_final, f, indent=2)
    print(f"Resultados guardados en: {out_path}")
    return resultado_final


def comparar_fix_salidas():
    """Corre el backtest con la lógica de salidas VIEJA (asimétrica — el bug que
    hacía avg_loss ≈ 3x avg_win) y la NUEVA (simétrica, fix 2026-06-08) sobre los
    mismos datos históricos, para medir el impacto real del cambio antes de
    confiar en él semanas en producción."""
    print("\n" + "#" * 55)
    print("# COMPARACIÓN: cierre por tendencia — antes vs después del fix")
    print("#" * 55)
    antes   = run_backtest(simetrico=False)
    despues = run_backtest(simetrico=True)

    sa, sd = antes["stats"], despues["stats"]
    print("\n" + "=" * 55)
    print("RESUMEN COMPARATIVO")
    print("=" * 55)
    print(f"{'Métrica':<22}{'Antes (asimétrico)':>18}{'Después (simétrico)':>20}")
    print("-" * 60)
    for label, key, fmt in [
        ("Operaciones",        "n_ops",          "{:.0f}"),
        ("Win rate %",         "win_rate_pct",   "{:.1f}"),
        ("Profit factor",      "profit_factor",  "{:.2f}"),
        ("Avg win $",          "avg_win_usd",    "{:.2f}"),
        ("Avg loss $",         "avg_loss_usd",   "{:.2f}"),
        ("Ratio loss/win",     "ratio_loss_win", "{:.2f}"),
        ("PnL total $",        "pnl_total_usd",  "{:+.2f}"),
        ("Drawdown máx $",     "max_drawdown_usd","{:.2f}"),
    ]:
        va, vd = sa.get(key), sd.get(key)
        sva = fmt.format(va) if va is not None else "—"
        svd = fmt.format(vd) if vd is not None else "—"
        print(f"{label:<22}{sva:>18}{svd:>20}")
    print("=" * 60 + "\n")
    return antes, despues


if __name__ == "__main__":
    comparar_fix_salidas()
