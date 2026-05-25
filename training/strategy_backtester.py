import sys
import io
import json
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from data.yfinance_loader import cargar_dataframe
from agents.strategies.orb_strategy          import ORBStrategy
from agents.strategies.vwap_strategy         import VWAPStrategy
from agents.strategies.ema_trend_strategy    import EMATrendStrategy
from agents.strategies.supply_demand_strategy import SupplyDemandStrategy
from agents.strategies.first_pullback_strategy import FirstPullbackStrategy

TOURNAMENT_PATH = Path(__file__).parent.parent / "storage" / "strategy_tournament.json"
STORAGE_DIR     = Path(__file__).parent.parent / "storage"
MIN_TRADES      = 20


def _print_table(results):
    cols = [
        ("Estrategia",      "strategy",        18),
        ("Ops",             "n_ops",            5),
        ("Win%",            "win_rate",         7),
        ("PF",              "profit_factor",    6),
        ("PnL USD",         "pnl_total",       10),
        ("DD máx $",        "max_drawdown",    10),
        ("Racha -",         "max_loss_streak",  8),
        ("Avg Win",         "avg_win",          8),
        ("Avg Loss",        "avg_loss",         9),
    ]
    header = "  ".join(f"{c[0]:<{c[2]}}" for c in cols)
    sep    = "  ".join("-" * c[2] for c in cols)
    print(f"\n{'='*len(sep)}")
    print("TORNEO DE ESTRATEGIAS — NQ Futures (datos horarios)")
    print(f"{'='*len(sep)}")
    print(header)
    print(sep)
    for r in results:
        row = "  ".join(
            f"{str(r.get(c[1], '—')):<{c[2]}}" for c in cols
        )
        print(row)
    print(f"{'='*len(sep)}\n")


def run_tournament():
    print(f"\n{'='*60}")
    print("CARGANDO DATOS...")
    print(f"{'='*60}")

    df = cargar_dataframe(12000, interval="1h")
    print(f"Velas horarias cargadas: {len(df)}")

    strategies = [
        ORBStrategy(),
        VWAPStrategy(),
        EMATrendStrategy(),
        SupplyDemandStrategy(),
        FirstPullbackStrategy(),
    ]

    all_results = []

    for strategy in strategies:
        print(f"\n{'─'*60}")
        print(f"Backtesting: {strategy.name} — {strategy.description}")
        print(f"{'─'*60}")
        t0 = datetime.now()

        result = strategy.backtest(df)

        elapsed = (datetime.now() - t0).total_seconds()
        n_ops   = result.get('n_ops', 0)

        if n_ops < MIN_TRADES:
            print(f"  ⚠  Solo {n_ops} operaciones (mínimo {MIN_TRADES}). "
                  f"Estrategia con señales insuficientes.")
        else:
            print(f"  ✓  {n_ops} operaciones | Win rate: {result['win_rate']:.1f}% | "
                  f"PF: {result['profit_factor']:.2f} | PnL: ${result['pnl_total']:+,.2f} | "
                  f"Tiempo: {elapsed:.1f}s")

        # Strip trades from result before saving (keep summary only)
        summary = {k: v for k, v in result.items() if k != 'trades'}
        all_results.append(summary)

        # Save individual results (with trades)
        ind_path = STORAGE_DIR / f"backtest_{strategy.name.lower()}.json"
        with open(ind_path, 'w') as f:
            json.dump({
                'strategy':  strategy.name,
                'generado':  datetime.utcnow().isoformat(),
                'stats':     summary,
                'trades':    [
                    {k: str(v) if hasattr(v, 'isoformat') else v
                     for k, v in t.items()}
                    for t in result.get('trades', [])
                ],
            }, f, indent=2, default=str)
        print(f"  → Guardado en {ind_path.name}")

    # ── Tabla comparativa ─────────────────────────────────────────────────────
    _print_table(all_results)

    # ── Ganadora por profit factor ────────────────────────────────────────────
    valid   = [r for r in all_results if r.get('n_ops', 0) >= MIN_TRADES]
    if valid:
        winner  = max(valid, key=lambda r: r.get('profit_factor', 0))
        print(f"🏆  GANADORA: {winner['strategy']}  "
              f"(Profit Factor: {winner['profit_factor']:.4f})\n")
    else:
        winner = None
        print("⚠  Ninguna estrategia alcanzó el mínimo de operaciones.\n")

    # ── Guardar torneo ────────────────────────────────────────────────────────
    tournament = {
        'generado':   datetime.utcnow().isoformat(),
        'n_velas':    len(df),
        'ganadora':   winner['strategy'] if winner else None,
        'strategies': all_results,
    }
    STORAGE_DIR.mkdir(exist_ok=True)
    with open(TOURNAMENT_PATH, 'w') as f:
        json.dump(tournament, f, indent=2, default=str)
    print(f"Resultados del torneo guardados en: {TOURNAMENT_PATH}")

    return tournament


if __name__ == "__main__":
    run_tournament()
