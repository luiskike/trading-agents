"""
CAMINO B.3b — Refinamiento del lead de CROSS-SECTIONAL MOMENTUM.

El test base (backtest_cross_sectional.py) dio el primer SÍ PARCIAL: momentum supera el
control de azar (p=0.0087) y es OOS-estable, pero magnitud delgada (DSR 0.54, bootstrap CI
incluye 0). Esta pasada aplica los refinamientos ESTÁNDAR de la literatura de momentum
(no tuneo: mejoras con respaldo, sobre una señal que YA superó al azar):

  - skip-week: la señal salta los últimos S días (evita contaminación por reversión
    de corto plazo) → momentum "12-1" clásico.
  - vol-scaling: ponderar inverso a la volatilidad (risk-parity) en vez de equal-weight.
  - ensemble de lookbacks: score = promedio del z-score cross-sectional de los retornos
    a 14/30/60 días (más robusto que un solo lookback).
  - rebalanceo mensual (R=30) vs semanal (R=7): menos coste y menos ruido.

Grid disciplinado: skip{0,7} × weight{equal,invvol} × R{7,30} = 8 configs (deflación DSR=8).

CRITERIOS DE CONFIRMACIÓN PRE-FIJADOS (acordados antes de ver resultados):
  DSR>0.95  ∧  bootstrap CI95 de la media > 0  ∧  supera canastas aleatorias (p<0.05)
  ∧  OOS IS≥1.0 y OOS≥1.0  ∧  PF neto≥1.10.
Si ninguna config cumple → parar y reconvertir el proyecto. Sin deps nuevas.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from training.backtest_cross_sectional import _matriz  # noqa: E402
from training.backtest_swing_horizonte import _dsr  # noqa: E402

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-b3b-momentum-refinado-2026-06.md")
COST_LEG_RT = 0.0015
LOOKBACKS = [14, 30, 60]
SKIPS = [0, 7]
WEIGHTS = ["equal", "invvol"]
REBALANCEOS = [7, 30]
MIN_ACTIVOS = 6
VOL_WIN = 30
N_BOOT = 5000
N_CTRL = 3000
OOS_FRAC = 0.70
RNG = np.random.default_rng(7)


def _pf(p):
    g = p[p > 0].sum()
    q = -p[p <= 0].sum()
    return float(g / q) if q > 0 else None


def _block_boot(rets, block=4, iters=N_BOOT):
    n = len(rets)
    if n < 10:
        return None, None
    nb = int(np.ceil(n / block))
    medias = np.empty(iters)
    for b in range(iters):
        st = RNG.integers(0, n, size=nb)
        idx = (st[:, None] + np.arange(block)[None, :]).ravel() % n
        medias[b] = rets[idx[:n]].mean()
    return float(np.percentile(medias, 2.5)), float(np.mean(medias <= 0))


def _ensemble_score(M, ti, skip):
    """z-score cross-sectional promedio de retornos a 14/30/60d, saltando 'skip' días."""
    a = ti - skip
    cols = []
    for L in LOOKBACKS:
        if a - L < 0:
            return None
        cols.append(M.iloc[a] / M.iloc[a - L] - 1)
    df = pd.concat(cols, axis=1)
    z = (df - df.mean(axis=0)) / df.std(axis=0)
    return z.mean(axis=1)


def _backtest(M, dailyret, R, skip, weight):
    cols = M.columns
    w_prev = pd.Series(0.0, index=cols)
    gross, neto, struct = [], [], []
    ini = max(LOOKBACKS) + skip
    for ti in range(ini, len(M) - R, R):
        sc = _ensemble_score(M, ti, skip)
        if sc is None:
            continue
        fwd = M.iloc[ti + R] / M.iloc[ti] - 1
        vol = dailyret.iloc[ti - VOL_WIN : ti].std()
        keep = sc.notna() & fwd.notna() & vol.notna() & (vol > 0)
        sc, f, v = sc[keep], fwd[keep], vol[keep]
        if len(sc) < MIN_ACTIVOS:
            continue
        k = max(2, int(len(sc) * 0.2))
        longs = list(sc.nlargest(k).index)
        shorts = list(sc.nsmallest(k).index)
        if weight == "equal":
            wl = pd.Series(1.0 / k, index=longs)
            ws = pd.Series(1.0 / k, index=shorts)
        else:
            il = 1.0 / v[longs]
            wl = il / il.sum()
            isr = 1.0 / v[shorts]
            ws = isr / isr.sum()
        w = pd.Series(0.0, index=cols)
        w[longs] += wl.values
        w[shorts] -= ws.values
        g = float((w.reindex(f.index).fillna(0) * f).sum())
        turnover = 0.5 * (w - w_prev).abs().sum()
        cost = turnover * COST_LEG_RT
        gross.append(g)
        neto.append(g - cost)
        struct.append((f.to_numpy(), v.to_numpy(), k))
        w_prev = w
    return np.array(gross), np.array(neto), struct


def _control(struct, weight, iters=N_CTRL):
    medias = np.empty(iters)
    for b in range(iters):
        per = np.empty(len(struct))
        for i, (f, v, k) in enumerate(struct):
            idx = RNG.permutation(len(f))
            li, si = idx[:k], idx[k : 2 * k]
            if weight == "equal":
                per[i] = f[li].mean() - f[si].mean()
            else:
                wl = 1.0 / v[li]
                wl /= wl.sum()
                ws = 1.0 / v[si]
                ws /= ws.sum()
                per[i] = float((wl * f[li]).sum() - (ws * f[si]).sum())
        medias[b] = per.mean()
    return medias


def _stats(cfg, gross, neto, n_years, n_trials, struct=None, weight=None, extra=False):
    if len(neto) < 10:
        return {**cfg, "n": len(neto), "insuf": True}
    k = int(len(neto) * OOS_FRAC)
    tpa = len(neto) / n_years
    sharpe = neto.mean() / neto.std(ddof=1) * math.sqrt(tpa) if neto.std(ddof=1) > 0 else 0.0
    out = {
        **cfg,
        "n": int(len(neto)),
        "wr": round(float(np.mean(neto > 0) * 100), 1),
        "gross_pct": round(float(gross.mean()) * 100, 3),
        "avg_neto_pct": round(float(neto.mean()) * 100, 3),
        "pf_neto": round(_pf(neto), 3) if _pf(neto) else None,
        "sharpe_anual": round(float(sharpe), 3),
        "pf_is": round(_pf(neto[:k]), 3) if _pf(neto[:k]) else None,
        "pf_oos": round(_pf(neto[k:]), 3) if _pf(neto[k:]) else None,
        **_dsr(neto, n_trials),
    }
    if extra:
        lo, p_le0 = _block_boot(neto)
        out["boot_ci95_lo_pct"] = round(lo * 100, 4) if lo is not None else None
        out["boot_p_media_le0"] = round(p_le0, 4) if p_le0 is not None else None
        ctrl = _control(struct, weight)
        out["ctrl_gross_pct"] = round(float(ctrl.mean()) * 100, 4)
        out["p_vs_aleatorio"] = round(float(np.mean(ctrl >= gross.mean())), 4)
    return out


def _cumple(s):
    return bool(
        s
        and not s.get("insuf")
        and s.get("dsr", 0) > 0.95
        and (s.get("boot_ci95_lo_pct") or -1) > 0
        and s.get("boot_p_media_le0", 1) < 0.05
        and s.get("p_vs_aleatorio", 1) < 0.05
        and s.get("pf_neto")
        and s["pf_neto"] >= 1.10
        and s.get("pf_is")
        and s.get("pf_oos")
        and s["pf_is"] >= 1.0
        and s["pf_oos"] >= 1.0
    )


def main():
    print("Cargando universo (cache)...")
    M = _matriz()
    dailyret = M.pct_change()
    n_years = max(1.0, (M.index[-1] - M.index[0]).days / 365.25)
    print(
        f"Universo {M.shape[1]} activos | {len(M)} días (~{n_years:.1f}a) | "
        f"refinamientos: skip+vol-scaling+ensemble+rebalanceo\n"
    )

    n_trials = len(SKIPS) * len(WEIGHTS) * len(REBALANCEOS)
    print(
        f"  {'R':>3}{'skip':>6}{'weight':>8}{'N':>5}{'gross%':>8}{'neto%':>8}{'PF':>7}{'DSR':>7}{'IS→OOS':>13}"
    )
    barrido = []
    cache = {}
    for R in REBALANCEOS:
        for skip in SKIPS:
            for weight in WEIGHTS:
                g, nt, st = _backtest(M, dailyret, R, skip, weight)
                cfg = {"R": R, "skip": skip, "weight": weight}
                cache[(R, skip, weight)] = (g, nt, st)
                s = _stats(cfg, g, nt, n_years, n_trials)
                barrido.append(s)
                if s.get("insuf"):
                    print(f"  {R:>3}{skip:>6}{weight:>8}{s['n']:>5}  (insuf)")
                    continue
                print(
                    f"  {R:>3}{skip:>6}{weight:>8}{s['n']:>5}{s['gross_pct']:>8.2f}"
                    f"{s['avg_neto_pct']:>8.2f}{str(s['pf_neto']):>7}{s['dsr']:>7}"
                    f"{f'{s["pf_is"]}→{s["pf_oos"]}':>13}"
                )

    # test completo sobre las candidatas con OOS estable (orden por DSR)
    cands = [
        s
        for s in barrido
        if not s.get("insuf")
        and s["n"] >= 20
        and s["pf_is"]
        and s["pf_oos"]
        and s["pf_is"] >= 1.0
        and s["pf_oos"] >= 1.0
        and s["pf_neto"]
    ]
    cands.sort(key=lambda s: s["dsr"], reverse=True)
    full_list = []
    print("\n--- Test estadístico completo (candidatas con OOS estable) ---")
    for s in cands[:3]:
        g, nt, st = cache[(s["R"], s["skip"], s["weight"])]
        full = _stats(
            {"R": s["R"], "skip": s["skip"], "weight": s["weight"]},
            g,
            nt,
            n_years,
            n_trials,
            struct=st,
            weight=s["weight"],
            extra=True,
        )
        full_list.append(full)
        ok = "✓ CUMPLE" if _cumple(full) else "✗"
        print(
            f"  R={full['R']} skip={full['skip']} {full['weight']}: PF={full['pf_neto']} "
            f"DSR={full['dsr']} boot_lo={full['boot_ci95_lo_pct']}% p_boot={full['boot_p_media_le0']} "
            f"p_azar={full['p_vs_aleatorio']} OOS={full['pf_is']}→{full['pf_oos']}  {ok}"
        )

    confirmadas = [f for f in full_list if _cumple(f)]
    if confirmadas:
        b = confirmadas[0]
        ver = (
            f"EDGE CONFIRMADO — R={b['R']} skip={b['skip']} {b['weight']}: PF {b['pf_neto']}, "
            f"DSR {b['dsr']}, CI95 media>0, supera azar (p={b['p_vs_aleatorio']}), OOS estable. "
            "Cumple TODOS los criterios pre-fijados. Siguiente: walk-forward + sizing + paper IB."
        )
    else:
        mejor = max(full_list, key=lambda s: s["dsr"], default=None)
        ver = (
            "Refinamiento NO alcanza el listón pre-fijado — "
            + (
                f"mejor DSR {mejor['dsr']} (necesita >0.95), boot p={mejor['boot_p_media_le0']}, "
                f"azar p={mejor['p_vs_aleatorio']}. "
                if mejor
                else "ninguna candidata. "
            )
            + "El edge es real pero demasiado delgado para arriesgar. Decisión acordada: PARAR y "
            "reconvertir el proyecto a motor de I+D/validación."
        )
    print(f"\n>>> VEREDICTO: {ver}")

    out = BASE / "storage" / "backtest_cross_sectional_refinado.json"
    out.write_text(
        json.dumps(
            {
                "barrido": barrido,
                "full": full_list,
                "veredicto": ver,
                "criterios": "DSR>0.95 & bootCI>0 & p_azar<0.05 & OOS>=1 & PF>=1.10",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    _nota(barrido, full_list, ver, M.shape[1], n_years)


def _nota(barrido, full_list, ver, n_act, n_years):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {s['R']} | {s['skip']} | {s['weight']} | {s['n']} | {s.get('gross_pct', '-')} | "
        f"{s.get('pf_neto', '-')} | {s.get('dsr', '-')} | {s.get('pf_is', '-')}→{s.get('pf_oos', '-')} |"
        for s in barrido
        if not s.get("insuf")
    )
    ext = "\n".join(
        f"| R={f['R']} skip={f['skip']} {f['weight']} | {f['pf_neto']} | {f['dsr']} | "
        f"{f.get('boot_ci95_lo_pct')}% | {f.get('p_vs_aleatorio')} | "
        f"{f['pf_is']}→{f['pf_oos']} | {'CUMPLE' if _cumple(f) else 'no'} |"
        for f in full_list
    )
    VAULT_NOTE.write_text(
        f"""# Camino B.3b — Momentum cross-sectional REFINADO (2026-06-17)

> Refinamiento del lead de [[camino-b3-cross-sectional-2026-06]] (que superó el azar p=0.0087
> pero con magnitud delgada). Mejoras estándar: skip-week, vol-scaling, ensemble de lookbacks,
> rebalanceo mensual. {n_act} activos, ~{n_years:.1f}a. Criterios CONFIRMADO pre-fijados.

| R | skip | weight | N | bruto% | PF neto | DSR | IS→OOS |
|---|---|---|---|---|---|---|---|
{fil}

## Test completo (candidatas)
| config | PF | DSR | boot_lo | p_azar | OOS | ¿cumple? |
|---|---|---|---|---|---|---|
{ext}

## Veredicto: {ver}

> Criterios pre-fijados: DSR>0.95 ∧ bootstrap CI95 media>0 ∧ supera azar (p<0.05) ∧ OOS≥1 ∧
> PF≥1.10. Ver [[project_redireccion_market_neutral]].
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
