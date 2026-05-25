import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
from agents.strategies.base_strategy import BaseStrategy

LOOKBACK   = 20   # períodos para detectar high/low
MAX_SEARCH = 10   # cuántas velas atrás buscar la ruptura


class FirstPullbackStrategy(BaseStrategy):
    name        = "FirstPullback"
    description = "First Pullback — ruptura + retroceso Fibonacci 38-62%"
    timeframe   = "1h"
    _min_window = 30

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < LOOKBACK + MAX_SEARCH + 3:
            return hold("FirstPullback: datos insuficientes")

        close = df['close'].values
        high  = df['high'].values
        low   = df['low'].values
        n     = len(close)

        current_close = close[-1]
        current_open  = float(df['open'].iloc[-1])

        # Buscar ruptura reciente (últimas MAX_SEARCH velas)
        breakout_bull = None
        breakout_bear = None

        for j in range(2, MAX_SEARCH + 1):
            if j + LOOKBACK >= n:
                break
            # Nivel de referencia: high/low de los 20 períodos ANTES del candle j
            ref_high = high[-(j + LOOKBACK):-(j)].max()
            ref_low  = low[ -(j + LOOKBACK):-(j)].min()

            # Ruptura alcista: vela -j cerró sobre el ref_high y la previa no
            if (close[-j] > ref_high and close[-j-1] <= ref_high
                    and breakout_bull is None):
                breakout_bull = {
                    'level':    ref_high,
                    'close':    close[-j],
                    'high':     high[-j],
                    'j':        j,
                }

            # Ruptura bajista
            if (close[-j] < ref_low and close[-j-1] >= ref_low
                    and breakout_bear is None):
                breakout_bear = {
                    'level':    ref_low,
                    'close':    close[-j],
                    'low':      low[-j],
                    'j':        j,
                }

        # ── Evaluar setup alcista ─────────────────────────────────────────
        if breakout_bull:
            move    = breakout_bull['close'] - breakout_bull['level']
            if move > 0:
                fib_62  = breakout_bull['close'] - 0.618 * move
                fib_38  = breakout_bull['close'] - 0.382 * move
                # Precio en zona de retroceso (38-62%) y vela alcista
                if fib_62 <= current_close <= fib_38 and current_close > current_open:
                    stop = float(low[-3:].min())
                    take = breakout_bull['high'] + move
                    return {
                        'signal':      'BUY',
                        'confidence':  0.75,
                        'entry_price': current_close,
                        'stop_loss':   stop,
                        'take_profit': take,
                        'reason':      f"FP BUY: retroceso Fib [{fib_62:.1f}, {fib_38:.1f}] "
                                       f"tras ruptura en {breakout_bull['level']:.1f}",
                    }

        # ── Evaluar setup bajista ─────────────────────────────────────────
        if breakout_bear:
            move = breakout_bear['level'] - breakout_bear['close']
            if move > 0:
                fib_62 = breakout_bear['close'] + 0.618 * move
                fib_38 = breakout_bear['close'] + 0.382 * move
                if fib_38 <= current_close <= fib_62 and current_close < current_open:
                    stop = float(high[-3:].max())
                    take = breakout_bear['low'] - move
                    return {
                        'signal':      'SELL',
                        'confidence':  0.75,
                        'entry_price': current_close,
                        'stop_loss':   stop,
                        'take_profit': take,
                        'reason':      f"FP SELL: retroceso Fib [{fib_38:.1f}, {fib_62:.1f}] "
                                       f"tras ruptura en {breakout_bear['level']:.1f}",
                    }

        return hold("FirstPullback: sin setup válido")
