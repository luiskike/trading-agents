"""
Recalcula el PROFIT FACTOR REAL de ATLAS descontando costos de transacción.

Los backtests guardaban PnL BRUTO (sin comisión ni slippage) — irreal. Este script
toma los 2,216 trades del backtest extendido (8 años, 1 contrato MNQ) y recalcula
PF / win rate / expectativa NETOS a varios niveles de costo round-trip, para saber
el PF real. Ver RAW/articulos/validacion-estado-proyecto-2026-06.

No re-corre el backtest (usa los trades ya guardados) → instantáneo.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
RESULTS = BASE / "storage" / "backtest_results_extendido_2019_2026.json"
VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/pf-real-con-costos-2026-06.md")
COSTOS = [0.0, 2.0, 3.0, 4.0]  # round-trip $/contrato (MNQ)


def _metricas(pnls: list[float]) -> dict:
    n = len(pnls)
    if n == 0:
        return {"n": 0}
    wins = [p for p in pnls if p > 0]
    g = sum(wins)
    p = -sum(x for x in pnls if x <= 0)
    return {
        "n": n,
        "wr": round(len(wins) / n * 100, 1),
        "pnl": round(sum(pnls), 0),
        "avg": round(sum(pnls) / n, 2),
        "pf": round(g / p, 3) if p > 0 else None,
    }


def main():
    data = json.loads(RESULTS.read_text())
    trades = data["trades"]
    # pnl_usd guardado es a 1 contrato y BRUTO
    bruto = [float(t["pnl_usd"]) for t in trades]
    print(
        f"Trades: {len(bruto)} | periodo {trades[0]['timestamp'][:10]} → "
        f"{trades[-1]['timestamp'][:10]} (1 contrato MNQ, bruto)"
    )

    print("\n" + "=" * 60)
    print(f"{'Costo RT':<12}{'N':>6}{'WinRate':>9}{'PnL$':>12}{'Avg$':>8}{'PF':>8}")
    print("-" * 60)
    sens = {}
    for c in COSTOS:
        neto = [b - c for b in bruto]
        m = _metricas(neto)
        sens[f"${c:.0f}"] = m
        etiqueta = "bruto" if c == 0 else f"${c:.0f}"
        wr = f"{m['wr']:.1f}%"
        pf = f"{m['pf']:.3f}" if m["pf"] is not None else "-"
        print(f"{etiqueta:<12}{m['n']:>6}{wr:>9}{m['pnl']:>+12,.0f}{m['avg']:>+8.2f}{pf:>8}")
    print("=" * 60)

    # PF neto por régimen a costo realista ($3)
    print("\nPF neto por régimen (costo $3 round-trip):")
    print(f"{'Régimen':<28}{'N':>6}{'WinRate':>9}{'PF':>8}")
    print("-" * 51)
    por_reg = {}
    regimenes = sorted(set(t["regimen"] for t in trades))
    for r in regimenes:
        neto = [float(t["pnl_usd"]) - 3.0 for t in trades if t["regimen"] == r]
        m = _metricas(neto)
        por_reg[r] = m
        wr = f"{m['wr']:.1f}%"
        pf = f"{m['pf']:.3f}" if m["pf"] is not None else "-"
        print(f"{r:<28}{m['n']:>6}{wr:>9}{pf:>8}")

    pf_bruto = sens["$0"]["pf"]
    pf_real = sens["$3"]["pf"]
    print(f"\n>>> PF bruto: {pf_bruto} | PF REAL (~$3 costos): {pf_real}")
    veredicto = (
        "RENTABLE tras costos"
        if pf_real and pf_real >= 1.10
        else "MARGINAL tras costos (PF~1.0)"
        if pf_real and pf_real >= 1.0
        else "NO rentable tras costos (PF<1.0)"
    )
    print(f">>> VEREDICTO: {veredicto}")

    out = BASE / "storage" / "pf_real_costos.json"
    out.write_text(
        json.dumps(
            {
                "sensibilidad": sens,
                "por_regimen_costo3": por_reg,
                "pf_bruto": pf_bruto,
                "pf_real_c3": pf_real,
                "veredicto": veredicto,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    _nota(sens, por_reg, pf_bruto, pf_real, veredicto, len(bruto))


def _nota(sens, por_reg, pf_bruto, pf_real, veredicto, n):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {'bruto' if k == '$0' else k} | {v['n']} | {v['wr']}% | "
        f"{v['pnl']:+,.0f} | {v['avg']:+.2f} | {v['pf'] if v['pf'] is not None else '-'} |"
        for k, v in sens.items()
    )
    freg = "\n".join(
        f"| {r} | {m['n']} | {m['wr']}% | {m['pf'] if m['pf'] is not None else '-'} |"
        for r, m in por_reg.items()
    )
    VAULT_NOTE.write_text(
        f"""# PF real de ATLAS con costos de transacción (2026-06-17)

> Recalculado con `training/recalcular_pf_costos.py` sobre los {n} trades del
> backtest extendido (8 años, 1 contrato MNQ). Los backtests guardaban PnL BRUTO;
> aquí se descuenta comisión+slippage. Ver [[validacion-estado-proyecto-2026-06]].

## Sensibilidad al costo (round-trip por contrato)
| Costo | N | WinRate | PnL$ | Avg$ | PF |
|-------|---|---------|------|------|-----|
{fil}

**PF bruto {pf_bruto} → PF REAL (~$3 costos) {pf_real}.**
Veredicto: **{veredicto}**.

## PF neto por régimen (costo $3)
| Régimen | N | WinRate | PF |
|---------|---|---------|-----|
{freg}

## Lectura
- El costo de transacción es real y no era contabilizado: confirma el hallazgo #1
  del [[validacion-estado-proyecto-2026-06|reality-check]].
- Si el PF real queda <1.10, el edge es **demasiado delgado para fondear** — el
  trabajo de mayor palanca sigue siendo **fortalecer el edge primario**, no afinar
  parámetros. Re-correr al mejorar las estrategias.
- El motor de backtest (`backtesting.py`) ahora descuenta costos por defecto
  (`INCLUIR_COSTOS=True`), así que los futuros backtests ya serán netos.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
