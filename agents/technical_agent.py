import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas_ta as ta
from agents.base import AgentBase


class TechnicalAgent(AgentBase):
    def __init__(self):
        super().__init__("TechnicalAgent")

    def analizar(self, df):
        if len(df) < 60:
            raise ValueError("Se necesitan al menos 60 velas para el análisis técnico.")

        df = df.copy()
        close = df["close"]

        sma20   = ta.sma(close, length=20)
        sma50   = ta.sma(close, length=50)
        rsi     = ta.rsi(close, length=14)
        macd_df = ta.macd(close, fast=12, slow=26, signal=9)
        bb_df   = ta.bbands(close, length=20, std=2)

        score   = 0.0
        senales = []

        s20   = float(sma20.iloc[-1])
        s50   = float(sma50.iloc[-1])
        precio = float(close.iloc[-1])

        # ── Estado SMA: alineación actual ─────────────────────────────────────
        if s20 > s50:
            score += 0.15
            senales.append(f"SMA20 {s20:.0f} > SMA50 {s50:.0f} (alcista)")
        else:
            score -= 0.15
            senales.append(f"SMA20 {s20:.0f} < SMA50 {s50:.0f} (bajista)")

        if precio > s20:
            score += 0.10
            senales.append(f"Precio {precio:.0f} sobre SMA20 {s20:.0f}")
        else:
            score -= 0.10
            senales.append(f"Precio {precio:.0f} bajo SMA20 {s20:.0f}")

        # Evento: cruce SMA esta vela (señal más fuerte)
        if sma20.iloc[-2] <= sma50.iloc[-2] and sma20.iloc[-1] > sma50.iloc[-1]:
            score += 0.10
            senales.append("Cruce alcista SMA20/SMA50")
        elif sma20.iloc[-2] >= sma50.iloc[-2] and sma20.iloc[-1] < sma50.iloc[-1]:
            score -= 0.10
            senales.append("Cruce bajista SMA20/SMA50")

        # ── RSI: estado + extremos ────────────────────────────────────────────
        rsi_val = float(rsi.iloc[-1])
        if rsi_val > 55:
            score += 0.10
            senales.append(f"RSI {rsi_val:.1f} — zona alcista")
        elif rsi_val < 45:
            score -= 0.10
            senales.append(f"RSI {rsi_val:.1f} — zona bajista")

        if rsi_val < 30:
            score += 0.10
            senales.append(f"RSI sobreventa ({rsi_val:.1f})")
        elif rsi_val > 70:
            score -= 0.10
            senales.append(f"RSI sobrecompra ({rsi_val:.1f})")

        # ── Bollinger Bands: estado + extremos ────────────────────────────────
        bb_cols  = bb_df.columns.tolist()
        bbu_col  = [c for c in bb_cols if "BBU" in c][0]
        bbm_col  = [c for c in bb_cols if "BBM" in c][0]
        bbl_col  = [c for c in bb_cols if "BBL" in c][0]
        bb_upper = float(bb_df[bbu_col].iloc[-1])
        bb_mid   = float(bb_df[bbm_col].iloc[-1])
        bb_lower = float(bb_df[bbl_col].iloc[-1])

        if precio > bb_mid:
            score += 0.10
            senales.append(f"Precio sobre BB mid ({bb_mid:.0f})")
        else:
            score -= 0.10
            senales.append(f"Precio bajo BB mid ({bb_mid:.0f})")

        if precio > bb_upper:
            score -= 0.10
            senales.append("Precio sobre banda superior BB")
        elif precio < bb_lower:
            score += 0.10
            senales.append("Precio bajo banda inferior BB")

        # ── MACD: estado actual + evento de cruce ─────────────────────────────
        macd_val  = float(macd_df["MACD_12_26_9"].iloc[-1])
        sig_val   = float(macd_df["MACDs_12_26_9"].iloc[-1])
        macd_prev = float(macd_df["MACD_12_26_9"].iloc[-2])
        sig_prev  = float(macd_df["MACDs_12_26_9"].iloc[-2])

        if macd_val > sig_val:
            score += 0.10
            senales.append(f"MACD {macd_val:.1f} > signal {sig_val:.1f}")
        else:
            score -= 0.10
            senales.append(f"MACD {macd_val:.1f} < signal {sig_val:.1f}")

        if macd_prev <= sig_prev and macd_val > sig_val:
            score += 0.10
            senales.append("Cruce alcista MACD (evento)")
        elif macd_prev >= sig_prev and macd_val < sig_val:
            score -= 0.10
            senales.append("Cruce bajista MACD (evento)")

        score = float(max(-1.0, min(1.0, score)))

        if score > 0.2:
            estado = "Sesgo alcista"
        elif score < -0.2:
            estado = "Sesgo bajista"
        else:
            estado = "Mercado neutral"

        output = {
            "score":           round(score, 4),
            "senales_activas": senales,
            "rsi":             round(rsi_val, 2),
            "macd":            round(macd_val, 2),
            "sma20":           round(s20, 2),
            "sma50":           round(s50, 2),
            "precio_actual":   round(precio, 2),
            "explicacion":     f"{estado}. Score: {score:.2f}. Señales: {len(senales)}.",
        }

        self.guardar_output(output, abs(score))
        return output
