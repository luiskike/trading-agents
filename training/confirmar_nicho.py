"""
Confirmación dura del edge del nicho (SOBREEXTENDIDO + TENDENCIA_BAJISTA_FUERTE)
y backtest SOLO-NICHO con curva de equity neta.

Dos pruebas (sobre los 2,216 trades del backtest extendido, NETO de costos):
1. PERMUTACIÓN corregida por selección: como elegimos los 2 mejores regímenes de 5,
   el null es "mejor-2-de-5 regímenes aleatorios". p<0.05 = el nicho bate al azar.
2. DEFLATED SHARPE RATIO (Bailey & López de Prado 2014): corrige el Sharpe por sesgo
   de selección (N trials), longitud de muestra, asimetría y curtosis. DSR>0.95 =
   Sharpe significativamente >0 tras la corrección.
Más: backtest solo-nicho (equity neta, PF, max drawdown, Sharpe) vs estrategia completa.

No re-corre el backtest; usa los trades guardados. statistics.NormalDist (sin scipy).
"""

import json
import math
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
RESULTS = BASE / "storage" / "backtest_results_extendido_2019_2026.json"
VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/confirmacion-nicho-2026-06.md")
COSTO_RT = 3.0
NICHO = ["SOBREEXTENDIDO", "TENDENCIA_BAJISTA_FUERTE"]
B = 20000
N_TRIALS = 5  # nº de regímenes considerados (espacio de búsqueda)
GAMMA = 0.5772156649  # Euler-Mascheroni
Z = NormalDist()


def _sharpe(x: np.ndarray) -> float:
    return float(x.mean() / x.std(ddof=1)) if len(x) > 1 and x.std(ddof=1) > 0 else 0.0


def _pf(x: np.ndarray):
    g = x[x > 0].sum()
    p = -x[x <= 0].sum()
    return float(g / p) if p > 0 else None


def _psr(sr, sr_star, n, skew, kurt):
    """Probabilistic Sharpe Ratio: P(SR_real > sr_star)."""
    denom = math.sqrt(max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return Z.cdf((sr - sr_star) * math.sqrt(n - 1) / denom)


def _max_drawdown(equity: np.ndarray) -> float:
    peak = np.maximum.accumulate(equity)
    return float((equity - peak).min())


def main():
    trades = json.loads(RESULTS.read_text())["trades"]
    net = np.array([float(t["pnl_usd"]) - COSTO_RT for t in trades])
    regs = np.array([t["regimen"] for t in trades])
    regimenes = sorted(set(regs.tolist()))
    nicho_mask = np.isin(regs, NICHO)
    nicho = net[nicho_mask]
    rng = np.random.default_rng(42)

    print(f"Trades: {len(net)} | nicho (SOBREEXT+TBF): {len(nicho)} | NETO ${COSTO_RT}/RT\n")

    # ── 1. Permutación corregida (mejor-2-de-5) ───────────────────────────────
    obs_mean = float(nicho.mean())
    mejores2 = np.empty(B)
    for i in range(B):
        perm = rng.permutation(net)
        means = {r: perm[regs == r].mean() for r in regimenes}
        top2 = sorted(means, key=means.get)[-2:]
        mejores2[i] = perm[np.isin(regs, top2)].mean()
    p_corr = (np.sum(mejores2 >= obs_mean) + 1) / (B + 1)
    print(
        f"[1] Permutación (mejor-2-de-5): media nicho ${obs_mean:+.2f} | "
        f"p corregido = {p_corr:.4f} → "
        f"{'significativo' if p_corr < 0.05 else 'NO significativo'}"
    )

    # ── 2. Deflated Sharpe Ratio ──────────────────────────────────────────────
    sr_nicho = _sharpe(nicho)  # Sharpe por trade
    srs = np.array([_sharpe(net[regs == r]) for r in regimenes])
    var_sr = float(srs.var(ddof=1))
    # SR* = benchmark esperado del máximo de N trials
    sr_star = math.sqrt(var_sr) * (
        (1 - GAMMA) * Z.inv_cdf(1 - 1.0 / N_TRIALS)
        + GAMMA * Z.inv_cdf(1 - 1.0 / (N_TRIALS * math.e))
    )
    m = nicho.mean()
    s = nicho.std(ddof=1)
    skew = float(((nicho - m) ** 3).mean() / s**3)
    kurt = float(((nicho - m) ** 4).mean() / s**4)  # no-excess (normal=3)
    psr0 = _psr(sr_nicho, 0.0, len(nicho), skew, kurt)
    dsr = _psr(sr_nicho, sr_star, len(nicho), skew, kurt)
    print(
        f"[2] Sharpe nicho (por trade) = {sr_nicho:.4f} | SR* (benchmark "
        f"selección, N={N_TRIALS}) = {sr_star:.4f}"
    )
    print(
        f"    PSR(>0) = {psr0:.3f} | DEFLATED SR = {dsr:.3f} → "
        f"{'SIGNIFICATIVO (>0.95)' if dsr > 0.95 else 'NO significativo'}"
    )

    # ── 3. Backtest solo-nicho (cronológico, equity neta) ─────────────────────
    idx = [i for i, t in enumerate(trades) if nicho_mask[i]]
    idx.sort(key=lambda i: trades[i]["timestamp"])
    serie = np.array([net[i] for i in idx])
    equity = np.cumsum(serie)
    años = sorted(set(int(trades[i]["anio"]) for i in idx))
    n_años = len(años)
    sharpe_anual = sr_nicho * math.sqrt(len(serie) / n_años) if n_años else 0.0
    full_pf = _pf(net)
    nicho_pf = _pf(serie)
    print(
        f"\n[3] SOLO-NICHO: n={len(serie)} | PF {nicho_pf:.3f} | "
        f"PnL neto ${equity[-1]:+,.0f} | max DD ${_max_drawdown(equity):,.0f}"
    )
    print(
        f"    Sharpe anualizado ≈ {sharpe_anual:.2f} | trades/año ≈ "
        f"{len(serie) / n_años:.0f} | tiempo en mercado: {len(serie)}/{len(net)} "
        f"({len(serie) / len(net) * 100:.0f}% de los trades)"
    )
    print(f"    Comparación PF: completa {full_pf:.3f} → solo-nicho {nicho_pf:.3f}")

    # Veredicto
    votos = sum([p_corr < 0.05, dsr > 0.95])
    ver = (
        "EDGE CONFIRMADO"
        if votos == 2
        else "NO confirmado (probable sesgo de selección)"
        if votos == 0
        else "AMBIGUO (1 de 2 pruebas)"
    )
    print(
        f"\n>>> CONFIRMACIÓN DEL NICHO: {ver}  "
        f"(permutación {'✓' if p_corr < 0.05 else '✗'}, DSR {'✓' if dsr > 0.95 else '✗'})"
    )

    res = {
        "n_total": len(net),
        "n_nicho": len(nicho),
        "permutacion_p_corregido": round(float(p_corr), 4),
        "sharpe_nicho_portrade": round(sr_nicho, 4),
        "sr_star_seleccion": round(sr_star, 4),
        "psr_vs0": round(float(psr0), 4),
        "deflated_sharpe": round(float(dsr), 4),
        "solo_nicho": {
            "n": len(serie),
            "pf": round(nicho_pf, 3) if nicho_pf else None,
            "pnl_neto": round(float(equity[-1]), 0),
            "max_drawdown": round(_max_drawdown(equity), 0),
            "sharpe_anual": round(sharpe_anual, 2),
            "trades_por_anio": round(len(serie) / n_años, 1),
            "pct_trades": round(len(serie) / len(net) * 100, 1),
            "pf_estrategia_completa": round(full_pf, 3) if full_pf else None,
        },
        "veredicto": ver,
    }
    out = BASE / "storage" / "confirmacion_nicho.json"
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nGuardado: {out}")
    _nota(res)


def _nota(r: dict):
    if not VAULT_NOTE.parent.exists():
        return
    sn = r["solo_nicho"]
    VAULT_NOTE.write_text(
        f"""# Confirmación dura del nicho + backtest solo-nicho (2026-06-17)

> Nicho = SOBREEXTENDIDO + TENDENCIA_BAJISTA_FUERTE, NETO de costos (${COSTO_RT}/RT),
> sobre los {r["n_total"]} trades del backtest extendido ({r["n_nicho"]} del nicho).
> Ver [[edge-regimenes-supervivientes-2026-06]], [[pf-real-con-costos-2026-06]].

## 1. Permutación corregida por selección (mejor-2-de-5 regímenes)
p corregido = **{r["permutacion_p_corregido"]}** →
{"significativo (<0.05)" if r["permutacion_p_corregido"] < 0.05 else "NO significativo (≥0.05)"}.

## 2. Deflated Sharpe Ratio (Bailey & López de Prado)
- Sharpe nicho (por trade) = {r["sharpe_nicho_portrade"]}
- SR* (benchmark de selección, N={N_TRIALS} regímenes) = {r["sr_star_seleccion"]}
- PSR(SR>0) = {r["psr_vs0"]} | **Deflated SR = {r["deflated_sharpe"]}** →
  {"SIGNIFICATIVO (>0.95)" if r["deflated_sharpe"] > 0.95 else "NO significativo"}

## 3. Backtest solo-nicho (equity neta)
| Métrica | Solo-nicho | Estrategia completa |
|---|---|---|
| PF | **{sn["pf"]}** | {sn["pf_estrategia_completa"]} |
| PnL neto | ${sn["pnl_neto"]:+,.0f} | (≈0.99 PF) |
| Max drawdown | ${sn["max_drawdown"]:,.0f} | — |
| Sharpe anualizado | {sn["sharpe_anual"]} | — |
| Trades/año | {sn["trades_por_anio"]} | — |
| % de trades | {sn["pct_trades"]}% | 100% |

## Veredicto
**{r["veredicto"]}**

> Interpretación: "EDGE CONFIRMADO" exige permutación <0.05 Y Deflated SR >0.95.
> Si NO se confirma, el PF ~1.12 del nicho es probablemente sesgo de selección /
> ruido — NO reorientar la estrategia hacia él todavía; seguir acumulando datos del
> nicho (es raro: ~{sn["trades_por_anio"]:.0f} trades/año) y/o mejorar el edge primario.
> Nada de esto cambia operaciones en vivo.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
