import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
from agents.strategies.base_strategy import BaseStrategy


class VWAPStrategy(BaseStrategy):
    name        = "VWAP"
    description = "VWAP Reversion — reversión a la media ponderada por volumen"
    timeframe   = "1h"
    _min_window = 10

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < 5:
            return hold("VWAP: datos insuficientes")

        # Filtrar velas del día actual (misma fecha de la última vela, en ET)
        try:
            df_et = df.copy()
            if df_et.index.tz is None:
                df_et.index = df_et.index.tz_localize('UTC')
            df_et.index = df_et.index.tz_convert('America/New_York')
        except Exception:
            df_et = df.copy()

        today      = df_et.index[-1].date()
        today_mask = df_et.index.date == today
        today_df   = df_et[today_mask]

        if len(today_df) < 3:
            return hold("VWAP: menos de 3 velas del día para calcular VWAP")

        # VWAP acumulado del día
        tp    = (today_df['high'] + today_df['low'] + today_df['close']) / 3.0
        vwap  = (tp * today_df['volume']).cumsum() / today_df['volume'].cumsum()

        current_vwap  = float(vwap.iloc[-1])
        current_price = float(df['close'].iloc[-1])

        # Desviación estándar del precio vs VWAP
        diff   = today_df['close'] - vwap
        std_dev = float(diff.std())

        if std_dev < 0.01:
            return hold(f"VWAP: std muy pequeño ({std_dev:.4f})")

        z_score = (current_price - current_vwap) / std_dev

        if z_score < -1.5:
            stop = current_vwap - 2.0 * std_dev
            take = current_vwap
            return {
                'signal':      'BUY',
                'confidence':  min(abs(z_score) / 3.0, 1.0),
                'entry_price': current_price,
                'stop_loss':   stop,
                'take_profit': take,
                'reason':      f"VWAP BUY: z={z_score:.2f}. Precio {current_price:.1f} < "
                               f"VWAP {current_vwap:.1f} - 1.5σ",
            }
        elif z_score > 1.5:
            stop = current_vwap + 2.0 * std_dev
            take = current_vwap
            return {
                'signal':      'SELL',
                'confidence':  min(abs(z_score) / 3.0, 1.0),
                'entry_price': current_price,
                'stop_loss':   stop,
                'take_profit': take,
                'reason':      f"VWAP SELL: z={z_score:.2f}. Precio {current_price:.1f} > "
                               f"VWAP {current_vwap:.1f} + 1.5σ",
            }
        else:
            return hold(f"VWAP neutral. z={z_score:.2f}, VWAP={current_vwap:.1f}")
