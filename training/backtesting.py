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


def run_backtest():
    print("=" * 55)
    print("BACKTESTING — NQ Futures (último año, datos horarios)")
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

        # Simular el resultado en las siguientes velas
        stop_loss   = precio_actual - stop_pts if direccion == "BUY" else precio_actual + stop_pts
        take_profit = precio_actual + take_pts if direccion == "BUY" else precio_actual - take_pts

        ganadora  = False
        pnl_pts   = 0.0
        resultado = "sin_cierre"
        j = i + 1

        while j < len(rows_list) and j < i + 24:
            _, futura = rows_list[j]
            h = float(futura["high"])
            l = float(futura["low"])

            if direccion == "BUY":
                if l <= stop_loss:
                    pnl_pts = -(stop_pts)
                    resultado = "stop"
                    break
                if h >= take_profit:
                    pnl_pts = take_pts
                    ganadora = True
                    resultado = "take"
                    break
            else:
                if h >= stop_loss:
                    pnl_pts = -(stop_pts)
                    resultado = "stop"
                    break
                if l <= take_profit:
                    pnl_pts = take_pts
                    ganadora = True
                    resultado = "take"
                    break
            j += 1

        if resultado == "sin_cierre":
            continue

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
        print(f"  PnL total simulado    : ${pnl_total:+,.2f}")
        print(f"  Drawdown máximo       : ${max_dd:,.2f}")
        print(f"{'='*55}\n")

        stats = {
            "n_ops":         n_ops,
            "ganadoras":     len(wins),
            "perdedoras":    len(losses),
            "win_rate_pct":  round(win_rate, 2),
            "profit_factor": round(pf, 4) if pf != float("inf") else None,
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
    with open(RESULTS_PATH, "w") as f:
        json.dump(resultado_final, f, indent=2)
    print(f"Resultados guardados en: {RESULTS_PATH}")
    return resultado_final


if __name__ == "__main__":
    run_backtest()
