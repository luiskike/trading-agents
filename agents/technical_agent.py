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

        # --- Indicadores ---
        sma20 = ta.sma(close, length=20)
        sma50 = ta.sma(close, length=50)
        rsi   = ta.rsi(close, length=14)
        macd_df = ta.macd(close, fast=12, slow=26, signal=9)
        bb_df   = ta.bbands(close, length=20, std=2)

        score = 0.0
        senales = []

        # Cruce SMA20/SMA50
        if sma20.iloc[-2] <= sma50.iloc[-2] and sma20.iloc[-1] > sma50.iloc[-1]:
            score += 0.2
            senales.append("Cruce alcista SMA20/SMA50")
        elif sma20.iloc[-2] >= sma50.iloc[-2] and sma20.iloc[-1] < sma50.iloc[-1]:
            score -= 0.2
            senales.append("Cruce bajista SMA20/SMA50")

        # RSI
        rsi_val = float(rsi.iloc[-1])
        if rsi_val < 30:
            score += 0.2
            senales.append(f"RSI sobreventa ({rsi_val:.1f})")
        elif rsi_val > 70:
            score -= 0.2
            senales.append(f"RSI sobrecompra ({rsi_val:.1f})")

        # Bandas de Bollinger
        precio = float(close.iloc[-1])
        # pandas-ta 0.4.71b nombra las columnas con doble sufijo de std
        bb_upper = float(bb_df.iloc[:, 2].iloc[-1])  # BBU (col index 2)
        bb_lower = float(bb_df.iloc[:, 0].iloc[-1])  # BBL (col index 0)
        if precio > bb_upper:
            score -= 0.15
            senales.append("Precio sobre banda superior BB")
        elif precio < bb_lower:
            score += 0.15
            senales.append("Precio bajo banda inferior BB")

        # Cruce MACD
        macd_val  = float(macd_df["MACD_12_26_9"].iloc[-1])
        sig_val   = float(macd_df["MACDs_12_26_9"].iloc[-1])
        macd_prev = float(macd_df["MACD_12_26_9"].iloc[-2])
        sig_prev  = float(macd_df["MACDs_12_26_9"].iloc[-2])
        if macd_prev <= sig_prev and macd_val > sig_val:
            score += 0.15
            senales.append("Cruce alcista MACD")
        elif macd_prev >= sig_prev and macd_val < sig_val:
            score -= 0.15
            senales.append("Cruce bajista MACD")

        score = float(max(-1.0, min(1.0, score)))

        if score > 0.1:
            estado = "Sesgo alcista"
        elif score < -0.1:
            estado = "Sesgo bajista"
        else:
            estado = "Mercado neutral"

        output = {
            "score": round(score, 4),
            "senales_activas": senales,
            "rsi": round(rsi_val, 2),
            "macd": round(macd_val, 2),
            "precio_actual": round(precio, 2),
            "explicacion": f"{estado}. Score: {score:.2f}. Señales activas: {len(senales)}.",
        }

        self.guardar_output(output, abs(score))
        return output
