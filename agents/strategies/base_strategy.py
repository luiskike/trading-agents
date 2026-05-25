from abc import ABC, abstractmethod
from collections import defaultdict

TICK_SIZE  = 0.25
TICK_VALUE = 0.50


class BaseStrategy(ABC):
    name        = "BaseStrategy"
    description = ""
    timeframe   = "1h"
    _min_window       = 50
    _max_trades_per_day = None  # None = unlimited

    @abstractmethod
    def generate_signal(self, df) -> dict:
        """
        Returns signal dict for the last candle of df:
        {
            'signal':      'BUY' | 'SELL' | 'HOLD',
            'confidence':  float [0, 1],
            'entry_price': float,
            'stop_loss':   float,
            'take_profit': float,
            'reason':      str,
        }
        """

    # ── Backtest ──────────────────────────────────────────────────────────────

    def backtest(self, df, capital=10_000, risk_pct=0.01, dd_limit_pct=0.03):
        trades           = []
        position         = None
        daily_pnl        = {}
        daily_trade_cnt  = {}
        WIN              = 250

        for i in range(self._min_window, len(df)):
            date_key = df.index[i].strftime('%Y-%m-%d')

            # ── Check exit first ──────────────────────────────────────────
            if position is not None:
                h, l = float(df['high'].iloc[i]), float(df['low'].iloc[i])
                d    = position['direction']
                exited = False

                if d == 'BUY':
                    if l <= position['stop']:
                        pnl_pts, outcome = position['stop'] - position['entry'], 'stop'
                        exited = True
                    elif h >= position['take']:
                        pnl_pts, outcome = position['take'] - position['entry'], 'take'
                        exited = True
                else:
                    if h >= position['stop']:
                        pnl_pts, outcome = position['entry'] - position['stop'], 'stop'
                        exited = True
                    elif l <= position['take']:
                        pnl_pts, outcome = position['entry'] - position['take'], 'take'
                        exited = True

                if exited:
                    pnl_usd = round(
                        (pnl_pts / TICK_SIZE) * TICK_VALUE * position['qty'], 2
                    )
                    t_date = position['t_in'].strftime('%Y-%m-%d')
                    daily_pnl[t_date] = daily_pnl.get(t_date, 0.0) + pnl_usd
                    daily_trade_cnt[t_date] = daily_trade_cnt.get(t_date, 0) + 1
                    trades.append({
                        'entry_time': position['t_in'],
                        'exit_time':  df.index[i],
                        'direction':  d,
                        'entry':      position['entry'],
                        'stop':       position['stop'],
                        'take':       position['take'],
                        'pnl_usd':    pnl_usd,
                        'outcome':    outcome,
                        'qty':        position['qty'],
                    })
                    position = None
                continue  # never enter the same candle we exit (or while in position)

            # ── Guards before entry ───────────────────────────────────────
            if daily_pnl.get(date_key, 0.0) < -(capital * dd_limit_pct):
                continue
            if (self._max_trades_per_day is not None and
                    daily_trade_cnt.get(date_key, 0) >= self._max_trades_per_day):
                continue

            # ── Generate signal ───────────────────────────────────────────
            try:
                window = df.iloc[max(0, i - WIN): i + 1]
                sig    = self.generate_signal(window)
            except Exception:
                continue

            if sig.get('signal') not in ('BUY', 'SELL'):
                continue

            entry    = float(sig.get('entry_price', df['close'].iloc[i]))
            stop     = float(sig.get('stop_loss',  0))
            take     = float(sig.get('take_profit', 0))
            stop_pts = abs(entry - stop)
            if stop_pts < 0.01 or take == 0:
                continue

            risk_usd = capital * risk_pct
            qty      = max(1, round(risk_usd / ((stop_pts / TICK_SIZE) * TICK_VALUE)))

            position = {
                'direction': sig['signal'],
                'entry':     entry,
                'stop':      stop,
                'take':      take,
                'qty':       qty,
                't_in':      df.index[i],
            }

        return _compute_metrics(trades, self.name)


# ── Shared metrics helper ─────────────────────────────────────────────────────

def _compute_metrics(trades: list, strategy_name: str = "") -> dict:
    if not trades:
        return {
            'strategy': strategy_name, 'n_ops': 0,
            'win_rate': 0, 'profit_factor': 0, 'pnl_total': 0,
            'max_drawdown': 0, 'max_loss_streak': 0,
            'best_month': None, 'worst_month': None,
            'avg_win': 0, 'avg_loss': 0, 'trades': [],
        }

    wins   = [t for t in trades if t['pnl_usd'] > 0]
    losses = [t for t in trades if t['pnl_usd'] <= 0]
    n      = len(trades)

    sum_wins   = sum(t['pnl_usd'] for t in wins)
    sum_losses = abs(sum(t['pnl_usd'] for t in losses))
    pf         = (sum_wins / sum_losses) if sum_losses > 0 else 9999.0
    pnl_total  = sum(t['pnl_usd'] for t in trades)

    # Drawdown max
    cum = peak = max_dd = 0.0
    for t in trades:
        cum += t['pnl_usd']
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd

    # Max losing streak
    max_loss_streak = cur_loss = 0
    for t in trades:
        if t['pnl_usd'] <= 0:
            cur_loss += 1
            max_loss_streak = max(max_loss_streak, cur_loss)
        else:
            cur_loss = 0

    # Monthly PnL
    monthly = defaultdict(float)
    for t in trades:
        monthly[t['entry_time'].strftime('%Y-%m')] += t['pnl_usd']

    best  = max(monthly.items(), key=lambda x: x[1]) if monthly else (None, 0)
    worst = min(monthly.items(), key=lambda x: x[1]) if monthly else (None, 0)

    return {
        'strategy':        strategy_name,
        'n_ops':           n,
        'win_rate':        round(len(wins) / n * 100, 2),
        'profit_factor':   round(pf, 4),
        'pnl_total':       round(pnl_total, 2),
        'max_drawdown':    round(max_dd, 2),
        'max_loss_streak': max_loss_streak,
        'best_month':      {'month': best[0],  'pnl': round(best[1], 2)},
        'worst_month':     {'month': worst[0], 'pnl': round(worst[1], 2)},
        'avg_win':         round(sum_wins  / len(wins)   if wins   else 0, 2),
        'avg_loss':        round(sum_losses / len(losses) if losses else 0, 2),
        'trades':          trades,
    }
