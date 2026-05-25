import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas_ta as ta
from agents.strategies.base_strategy import BaseStrategy


class EMATrendStrategy(BaseStrategy):
    name        = "EMA"
    description = "EMA Trend Following — cruces EMA9/21 con filtro RSI"
    timeframe   = "1h"
    _min_window = 30

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < 25:
            return hold("EMA: datos insuficientes")

        ema9  = ta.ema(df['close'], length=9)
        ema21 = ta.ema(df['close'], length=21)
        rsi   = ta.rsi(df['close'], length=14)

        if ema9.isna().iloc[-1] or ema21.isna().iloc[-1] or ema9.isna().iloc[-2]:
            return hold("EMA: indicadores sin datos suficientes")

        price    = float(df['close'].iloc[-1])
        e9,  e21 = float(ema9.iloc[-1]),  float(ema21.iloc[-1])
        pe9, pe21 = float(ema9.iloc[-2]), float(ema21.iloc[-2])
        r         = float(rsi.iloc[-1]) if not rsi.isna().iloc[-1] else 50.0

        cross_up   = pe9 <= pe21 and e9 > e21
        cross_down = pe9 >= pe21 and e9 < e21

        stop_pts = abs(price - e21)

        if cross_up and price > e9 and price > e21 and 45 <= r <= 65:
            stop = e21
            take = price + 2.0 * stop_pts
            return {
                'signal':      'BUY',
                'confidence':  0.70,
                'entry_price': price,
                'stop_loss':   stop,
                'take_profit': take,
                'reason':      f"EMA BUY: EMA9 {e9:.1f} cruzó sobre EMA21 {e21:.1f}. "
                               f"RSI {r:.1f}",
            }
        elif cross_down and price < e9 and price < e21 and 35 <= r <= 55:
            stop = e21
            take = price - 2.0 * stop_pts
            return {
                'signal':      'SELL',
                'confidence':  0.70,
                'entry_price': price,
                'stop_loss':   stop,
                'take_profit': take,
                'reason':      f"EMA SELL: EMA9 {e9:.1f} cruzó bajo EMA21 {e21:.1f}. "
                               f"RSI {r:.1f}",
            }
        else:
            return hold(f"EMA: sin cruce. EMA9={e9:.1f}, EMA21={e21:.1f}, RSI={r:.1f}")
