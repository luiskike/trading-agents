import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
from agents.strategies.base_strategy import BaseStrategy


class ORBStrategy(BaseStrategy):
    name        = "ORB"
    description = "Opening Range Breakout — rompimiento del rango de las primeras 2h"
    timeframe   = "1h"
    _min_window       = 30
    _max_trades_per_day = 1

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < 10:
            return hold("ORB: datos insuficientes")

        # Convert to Eastern Time
        try:
            df_et = df.copy()
            df_et.index = df_et.index.tz_convert('America/New_York')
        except Exception:
            return hold("ORB: error convirtiendo timezone")

        current    = df_et.index[-1]
        cur_hour   = current.hour + current.minute / 60.0

        # Solo operar entre 9:30 y 12:00 ET
        if cur_hour < 9.5 or cur_hour >= 12.0:
            return hold(f"ORB: fuera de ventana ({current.strftime('%H:%M')} ET)")

        # Candles de la sesión de hoy (≥ 9:30 ET)
        today       = current.date()
        today_mask  = (df_et.index.date == today) & \
                      (df_et.index.hour * 60 + df_et.index.minute >= 570)  # 9h30m = 570 min
        today_bars  = df_et[today_mask]

        if len(today_bars) < 2:
            return hold("ORB: esperando 2 velas de sesión para definir rango")

        # El rango lo definen las primeras 2 velas del día
        range_bars = today_bars.iloc[:2]
        range_high = float(range_bars['high'].max())
        range_low  = float(range_bars['low'].min())
        range_size = range_high - range_low

        if range_size < 1:
            return hold("ORB: rango demasiado pequeño")

        current_close = float(df['close'].iloc[-1])

        if current_close > range_high:
            return {
                'signal':      'BUY',
                'confidence':  0.70,
                'entry_price': current_close,
                'stop_loss':   range_low,
                'take_profit': current_close + 1.5 * range_size,
                'reason':      f"ORB BUY: rompe high {range_high:.1f}. "
                               f"Rango [{range_low:.1f}, {range_high:.1f}]",
            }
        elif current_close < range_low:
            return {
                'signal':      'SELL',
                'confidence':  0.70,
                'entry_price': current_close,
                'stop_loss':   range_high,
                'take_profit': current_close - 1.5 * range_size,
                'reason':      f"ORB SELL: rompe low {range_low:.1f}. "
                               f"Rango [{range_low:.1f}, {range_high:.1f}]",
            }
        else:
            return hold(f"ORB: precio {current_close:.1f} dentro del rango "
                        f"[{range_low:.1f}, {range_high:.1f}]")
