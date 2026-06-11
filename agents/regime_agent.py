import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas_ta as ta
from agents.base import AgentBase

REGIMENES = {
    "TENDENCIA_ALCISTA_FUERTE": {
        "favorecidas":    ["ORB"],
        "desfavorecidas": ["VWAP"],
    },
    "TENDENCIA_BAJISTA_FUERTE": {
        "favorecidas":    ["ORB"],
        "desfavorecidas": ["VWAP"],
    },
    "RANGO_LATERAL": {
        "favorecidas":    ["VWAP", "SupplyDemand"],
        "desfavorecidas": ["ORB"],
    },
    "SOBREEXTENDIDO": {
        "favorecidas":    ["VWAP"],
        "desfavorecidas": ["ORB"],
    },
    "ALTA_VOLATILIDAD": {
        "favorecidas":    [],
        "desfavorecidas": [],
    },
}


class RegimeAgent(AgentBase):
    def __init__(self):
        super().__init__("RegimeAgent")

    def analizar(self, df):
        if len(df) < 50:
            output = self._hold("Datos insuficientes para detectar régimen.")
            self.guardar_output(output, 0.0)
            return output

        df = df.copy()
        close = df["close"]
        high  = df["high"]
        low   = df["low"]

        sma20 = ta.sma(close, length=20)
        sma50 = ta.sma(close, length=50)
        rsi   = ta.rsi(close, length=14)
        atr   = ta.atr(high, low, close, length=14)

        precio    = float(close.iloc[-1])
        s20       = float(sma20.iloc[-1])
        s50       = float(sma50.iloc[-1])
        rsi_val   = float(rsi.iloc[-1])
        atr_val   = float(atr.iloc[-1])
        atr_avg20 = float(atr.iloc[-20:].mean())

        # Cambio % en últimas 3 velas
        if len(close) >= 4:
            cambio_3h = (precio - float(close.iloc[-4])) / float(close.iloc[-4]) * 100
        else:
            cambio_3h = 0.0

        # ── Clasificar régimen ────────────────────────────────────────────────

        # ALTA_VOLATILIDAD: ATR > 200% del promedio
        if atr_avg20 > 0 and atr_val > 2.0 * atr_avg20:
            regimen    = "ALTA_VOLATILIDAD"
            confianza  = min((atr_val / atr_avg20 - 2.0) / 2.0 + 0.5, 1.0)
            ajuste     = 0.5
            explicacion = (
                f"Volatilidad extrema: ATR {atr_val:.1f} pts vs promedio {atr_avg20:.1f} pts "
                f"({atr_val/atr_avg20:.1f}x). Reduciendo tamaño de posición a la mitad."
            )

        # SOBREEXTENDIDO: RSI extremo
        elif rsi_val > 70 or rsi_val < 30:
            regimen    = "SOBREEXTENDIDO"
            confianza  = min(abs(rsi_val - 50) / 30, 1.0)
            ajuste     = 1.0
            dir_txt    = "sobrecompra" if rsi_val > 70 else "sobreventa"
            explicacion = (
                f"Mercado en {dir_txt}: RSI {rsi_val:.1f}. "
                f"El precio puede revertir hacia el VWAP."
            )

        # TENDENCIA_ALCISTA_FUERTE
        elif (precio > s20 > s50 and 50 < rsi_val < 75 and cambio_3h > 0.5):
            regimen    = "TENDENCIA_ALCISTA_FUERTE"
            confianza  = min(0.5 + cambio_3h / 4 + (rsi_val - 50) / 100, 1.0)
            ajuste     = 0.5
            explicacion = (
                f"Tendencia alcista fuerte: precio {precio:,.0f} sobre SMA20 {s20:,.0f} "
                f"y SMA50 {s50:,.0f}. RSI {rsi_val:.1f}. Subida {cambio_3h:+.2f}% en 3 velas. "
                f"Reduciendo tamaño a la mitad: el backtest extendido 2019-2026 muestra que "
                f"este régimen es el peor (-$6,699 en 119 ops, 42.9% win rate)."
            )

        # TENDENCIA_BAJISTA_FUERTE
        elif (precio < s20 < s50 and 25 < rsi_val < 50 and cambio_3h < -0.5):
            regimen    = "TENDENCIA_BAJISTA_FUERTE"
            confianza  = min(0.5 + abs(cambio_3h) / 4 + (50 - rsi_val) / 100, 1.0)
            ajuste     = 1.0
            explicacion = (
                f"Tendencia bajista fuerte: precio {precio:,.0f} bajo SMA20 {s20:,.0f} "
                f"y SMA50 {s50:,.0f}. RSI {rsi_val:.1f}. Caída {cambio_3h:+.2f}% en 3 velas."
            )

        # RANGO_LATERAL
        elif atr_avg20 > 0 and atr_val < 0.7 * atr_avg20:
            regimen    = "RANGO_LATERAL"
            confianza  = min(1.0 - atr_val / atr_avg20, 1.0)
            ajuste     = 1.0
            spread_pct = (max(float(close.iloc[-5:].max()), s20) -
                          min(float(close.iloc[-5:].min()), s20))
            explicacion = (
                f"Mercado lateral: ATR {atr_val:.1f} pts es el {atr_val/atr_avg20:.0%} "
                f"del promedio. El precio oscila entre {precio-spread_pct/2:,.0f} "
                f"y {precio+spread_pct/2:,.0f}."
            )

        else:
            # Ninguna condición dominante — etiquetar siempre como lateral
            if precio > s20 and cambio_3h > 0:
                bias = "sesgo alcista débil"
            elif precio < s20 and cambio_3h < 0:
                bias = "sesgo bajista débil"
            else:
                bias = "neutro"
            regimen    = "RANGO_LATERAL"
            confianza  = 0.3
            ajuste     = 1.0
            explicacion = (
                f"Régimen mixto ({bias}). Precio {precio:,.0f}, SMA20 {s20:,.0f}, "
                f"SMA50 {s50:,.0f}, RSI {rsi_val:.1f}. Sin condición dominante clara."
            )

        info     = REGIMENES[regimen]
        output = {
            "regimen":                regimen,
            "confianza":              round(confianza, 4),
            "estrategias_favorecidas":    info["favorecidas"],
            "estrategias_desfavorecidas": info["desfavorecidas"],
            "ajuste_tamanio":         ajuste,
            "rsi":                    round(rsi_val, 2),
            "atr":                    round(atr_val, 2),
            "atr_avg20":              round(atr_avg20, 2),
            "cambio_3h_pct":          round(cambio_3h, 3),
            "explicacion":            explicacion,
        }
        self.guardar_output(output, confianza)
        return output

    @staticmethod
    def _hold(razon: str) -> dict:
        return {
            "regimen":                    "RANGO_LATERAL",
            "confianza":                  0.0,
            "estrategias_favorecidas":    [],
            "estrategias_desfavorecidas": [],
            "ajuste_tamanio":             1.0,
            "rsi":                        50.0,
            "atr":                        0.0,
            "atr_avg20":                  0.0,
            "cambio_3h_pct":              0.0,
            "explicacion":                razon,
        }
