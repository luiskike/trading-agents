import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
import pytz
from agents.strategies.base_strategy import BaseStrategy

EASTERN          = pytz.timezone('America/New_York')
SESSION_START_H  = 9    # 9:00 ET  — primera vela (incluye el open 9:30 RTH)
SESSION_RANGE_H  = 10   # 10:00 ET — segunda vela del rango
SIGNAL_FROM_H    = 9.5  # señales válidas a partir de las 9:30 ET
SIGNAL_TO_H      = 11.5 # hasta las 11:30 ET (lección OP#14: acotar ventana temprana)
MIN_RANGE_PTS    = 50   # puntos mínimos para que el rango sea válido


class ORBStrategy(BaseStrategy):
    name              = "ORB"
    description       = "Opening Range Breakout — rango 9-11am ET, señales 11am-3pm ET"
    timeframe         = "1h"
    _min_window       = 30
    _max_trades_per_day = 1

    # ── Conversión de timezone ────────────────────────────────────────────────

    def _to_eastern(self, df):
        """Devuelve df con índice en Eastern Time."""
        df = df.copy()
        if df.index.tzinfo is None:
            df.index = df.index.tz_localize('UTC')
        df.index = df.index.tz_convert(EASTERN)
        return df

    # ── Signal ────────────────────────────────────────────────────────────────

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < 10:
            return hold("ORB: datos insuficientes")

        df_et   = self._to_eastern(df)
        current = df_et.index[-1]
        hour    = current.hour

        # Solo días hábiles
        if current.dayofweek >= 5:
            return hold("ORB: fin de semana")

        # Solo en la ventana de señal (9:30 - 11:30 ET)
        hour_frac = hour + current.minute / 60
        if hour_frac < SIGNAL_FROM_H or hour_frac >= SIGNAL_TO_H:
            return hold(f"ORB: fuera de ventana de señal ({current.strftime('%H:%M')} ET)")

        # Velas de hoy
        today      = current.date()
        today_mask = (df_et.index.date == today) & (df_et.index.dayofweek < 5)
        today_df   = df_et[today_mask]

        # Paso 3: rango de apertura = velas de 9am y 10am ET
        range_bars = today_df[today_df.index.hour.isin([SESSION_START_H, SESSION_RANGE_H])]

        if len(range_bars) < 2:
            return hold(f"ORB: rango incompleto ({len(range_bars)}/2 velas)")

        orb_high  = float(range_bars['high'].max())
        orb_low   = float(range_bars['low'].min())
        orb_range = orb_high - orb_low

        # Paso 5: filtro de rango mínimo
        if orb_range < MIN_RANGE_PTS:
            return hold(f"ORB: rango {orb_range:.1f} pts < mínimo {MIN_RANGE_PTS} pts")

        current_close = float(df['close'].iloc[-1])

        # Paso 4: señal de ruptura
        if current_close > orb_high:
            return {
                'signal':      'BUY',
                'confidence':  min(0.5 + (current_close - orb_high) / orb_range, 0.95),
                'entry_price': current_close,
                'stop_loss':   orb_low,
                'take_profit': current_close + 1.5 * orb_range,
                'reason':      f"ORB BUY: close {current_close:.1f} > ORB_High {orb_high:.1f} "
                               f"(rango {orb_range:.0f}pts)",
            }
        elif current_close < orb_low:
            return {
                'signal':      'SELL',
                'confidence':  min(0.5 + (orb_low - current_close) / orb_range, 0.95),
                'entry_price': current_close,
                'stop_loss':   orb_high,
                'take_profit': current_close - 1.5 * orb_range,
                'reason':      f"ORB SELL: close {current_close:.1f} < ORB_Low {orb_low:.1f} "
                               f"(rango {orb_range:.0f}pts)",
            }
        else:
            return hold(f"ORB: {current_close:.1f} dentro del rango "
                        f"[{orb_low:.1f}, {orb_high:.1f}] ({orb_range:.0f}pts)")
