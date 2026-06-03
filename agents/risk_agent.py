import sys
import yaml
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas_ta as ta
from agents.base import AgentBase
from data.db import connect
from data.yfinance_loader import cargar_dataframe

# NQ/MNQ tick size en puntos
TICK_SIZE = 0.25


class RiskAgent(AgentBase):
    def __init__(self):
        super().__init__("RiskAgent")
        cfg_path = Path(__file__).parent.parent / "config.yaml"
        with open(cfg_path) as f:
            cfg = yaml.safe_load(f)
        self.capital = float(cfg["trading"]["capital_inicial"])
        self.valor_por_tick = float(cfg["trading"]["valor_tick_mnq"])
        self.max_drawdown_pct = float(cfg.get("sistema", {}).get("max_drawdown_dia", 0.03))
        self.modo_aprendizaje = bool(cfg.get("sistema", {}).get("modo_aprendizaje", False))

    def _drawdown_hoy(self, precio_actual: float | None = None) -> float:
        """PnL realizado del día + PnL flotante de ops abiertas.

        Sin precio_actual solo cuenta trades cerrados (comportamiento anterior).
        Con precio_actual suma el P&L flotante de todas las ops abiertas para
        reflejar la exposición real al riesgo en tiempo real.
        """
        today = datetime.utcnow().strftime("%Y-%m-%d")
        with connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(pnl), 0.0) FROM trades "
                "WHERE fecha_cierre >= ? AND pnl IS NOT NULL",
                (today,)
            ).fetchone()
            pnl_cerrado = float(row[0])

            pnl_flotante = 0.0
            if precio_actual is not None:
                ops = conn.execute(
                    "SELECT precio_entrada, direccion FROM trades "
                    "WHERE fecha_cierre IS NULL AND autonoma=1"
                ).fetchall()
                for entrada, direccion in ops:
                    e = float(entrada or 0)
                    if direccion == "BUY":
                        pnl_flotante += (precio_actual - e) * 2.0
                    else:
                        pnl_flotante += (e - precio_actual) * 2.0

        return pnl_cerrado + pnl_flotante

    def analizar(self, df):
        if len(df) < 20:
            raise ValueError("Se necesitan al menos 20 velas para calcular ATR.")

        # Precio actual del df más fresco (1m o 1h según lo que pase el motor)
        precio_actual = float(df["close"].iloc[-1])

        # ATR siempre en velas 1h para dimensionar stops correctamente.
        # Con 1m: ATR~6 pts → stop 12 pts (se dispara con cualquier tick).
        # Con 1d: ATR~490 pts → stop 980 pts (absurdo para intraday).
        df_1h = cargar_dataframe(50, interval="1h")
        if len(df_1h) >= 20:
            atr_df = df_1h
        else:
            atr_df = df.copy()

        atr_series = ta.atr(atr_df["high"], atr_df["low"], atr_df["close"], length=14)
        atr = float(atr_series.iloc[-1])

        riesgo_max  = self.capital * 0.01       # 1 % del capital
        stop_puntos = 2 * atr
        take_puntos = 3 * atr

        stop_ticks = stop_puntos / TICK_SIZE
        tamano = riesgo_max / (stop_ticks * self.valor_por_tick)
        tamano = max(1, round(tamano))

        # BUY: stop debajo, take arriba
        stop_loss_buy   = round(precio_actual - stop_puntos, 2)
        take_profit_buy = round(precio_actual + take_puntos, 2)
        # SELL: stop arriba, take debajo
        stop_loss_sell   = round(precio_actual + stop_puntos, 2)
        take_profit_sell = round(precio_actual - take_puntos, 2)

        drawdown = self._drawdown_hoy(precio_actual)

        if self.modo_aprendizaje:
            operar     = True
            explicacion = (
                f"[Aprendizaje] Riesgo OK sin restricciones. "
                f"Tamaño: {tamano} contrato(s). "
                f"Stop: {stop_puntos:.1f} pts | Target: {take_puntos:.1f} pts | ATR: {atr:.1f}."
            )
        else:
            limite_drawdown = self.capital * self.max_drawdown_pct
            operar = drawdown > -limite_drawdown
            if operar:
                explicacion = (
                    f"Riesgo OK. Tamaño: {tamano} contrato(s). "
                    f"Stop: {stop_puntos:.1f} pts | Target: {take_puntos:.1f} pts | ATR: {atr:.1f}."
                )
            else:
                explicacion = (
                    f"Operación BLOQUEADA. Drawdown del día: ${drawdown:.2f} "
                    f"supera límite de ${-limite_drawdown:.2f}."
                )

        output = {
            "tamano_posicion":  tamano,
            "stop_loss":        stop_loss_buy,
            "take_profit":      take_profit_buy,
            "stop_loss_sell":   stop_loss_sell,
            "take_profit_sell": take_profit_sell,
            "atr":              round(atr, 2),
            "stop_puntos":      round(stop_puntos, 2),
            "take_puntos":      round(take_puntos, 2),
            "drawdown_hoy":     round(drawdown, 2),
            "operar":           operar,
            "explicacion":      explicacion,
        }

        self.guardar_output(output, 1.0)
        return output
