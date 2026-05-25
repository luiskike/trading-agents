import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
from agents.strategies.base_strategy import BaseStrategy

ZONE_TOL    = 0.005   # 0.5% tolerance to cluster levels
BOUNCE_PCT  = 0.003   # 0.3% minimum bounce to qualify
TOUCH_TOL   = 0.003   # 0.3% to consider price "touching" zone
MIN_TESTS   = 2


class SupplyDemandStrategy(BaseStrategy):
    name        = "SupplyDemand"
    description = "Supply & Demand Zones — zonas probadas al menos 2 veces"
    timeframe   = "1h"
    _min_window = 100

    # ── Zone detection ────────────────────────────────────────────────────────

    def _cluster(self, levels, tolerance=ZONE_TOL):
        if not levels:
            return []
        sorted_l = sorted(levels)
        clusters = []
        bucket   = [sorted_l[0]]
        for lvl in sorted_l[1:]:
            if lvl <= bucket[0] * (1 + tolerance):
                bucket.append(lvl)
            else:
                if len(bucket) >= MIN_TESTS:
                    clusters.append(float(np.mean(bucket)))
                bucket = [lvl]
        if len(bucket) >= MIN_TESTS:
            clusters.append(float(np.mean(bucket)))
        return clusters

    def _find_zones(self, df, window=100):
        sub  = df.iloc[-window:]
        lows  = sub['low'].values
        highs = sub['high'].values
        close = sub['close'].values
        n     = len(close)

        demand_cands = []
        supply_cands = []

        for i in range(2, n - 2):
            # Local low: bounce up
            if lows[i] == min(lows[max(0, i-2):i+3]):
                future_max = close[i+1:min(n, i+6)].max() if i+1 < n else lows[i]
                if future_max > lows[i] * (1 + BOUNCE_PCT):
                    demand_cands.append(lows[i])

            # Local high: rejection down
            if highs[i] == max(highs[max(0, i-2):i+3]):
                future_min = close[i+1:min(n, i+6)].min() if i+1 < n else highs[i]
                if future_min < highs[i] * (1 - BOUNCE_PCT):
                    supply_cands.append(highs[i])

        return {
            'demand': self._cluster(demand_cands),
            'supply': self._cluster(supply_cands),
        }

    # ── Signal ────────────────────────────────────────────────────────────────

    def generate_signal(self, df) -> dict:
        hold = lambda r: {
            'signal': 'HOLD', 'confidence': 0.0,
            'entry_price': float(df['close'].iloc[-1]),
            'stop_loss': 0.0, 'take_profit': 0.0, 'reason': r,
        }

        if len(df) < self._min_window:
            return hold("S&D: datos insuficientes")

        zones = self._find_zones(df, window=min(100, len(df)))
        price = float(df['close'].iloc[-1])

        # Check demand zones
        for lvl in zones['demand']:
            if abs(price - lvl) / lvl <= TOUCH_TOL:
                stop = lvl * (1 - 0.002)
                # Next supply zone above as target
                supply_above = [s for s in zones['supply'] if s > price]
                take = float(min(supply_above)) if supply_above else price + (price - stop) * 2
                return {
                    'signal':      'BUY',
                    'confidence':  0.65,
                    'entry_price': price,
                    'stop_loss':   stop,
                    'take_profit': take,
                    'reason':      f"S&D BUY: zona demanda {lvl:.1f}. "
                                   f"Stop {stop:.1f}, Take {take:.1f}",
                }

        # Check supply zones
        for lvl in sorted(zones['supply'], reverse=True):
            if abs(price - lvl) / lvl <= TOUCH_TOL:
                stop = lvl * (1 + 0.002)
                demand_below = [d for d in zones['demand'] if d < price]
                take = float(max(demand_below)) if demand_below else price - (stop - price) * 2
                return {
                    'signal':      'SELL',
                    'confidence':  0.65,
                    'entry_price': price,
                    'stop_loss':   stop,
                    'take_profit': take,
                    'reason':      f"S&D SELL: zona oferta {lvl:.1f}. "
                                   f"Stop {stop:.1f}, Take {take:.1f}",
                }

        n_d = len(zones['demand'])
        n_s = len(zones['supply'])
        return hold(f"S&D: sin zona activa. {n_d} demanda, {n_s} oferta cerca")
