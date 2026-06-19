"""
CAMINO B.2 — PAIRS TRADING BTC-ETH (market-neutral por cointegración).

Por qué este test es distinto a TODO lo anterior: es market-neutral (largo un activo,
corto el otro a la vez), así que la deriva alcista —que disfrazó de "edge" todo lo
direccional en NQ/BTC/ETH— se CANCELA por construcción. Si aparece rendimiento, no
puede ser beta; tiene que ser reversión real del spread. Ese es el punto.

Diseño (anti-lookahead, que es donde mienten el 90% de los backtests de pairs):
  - Hedge ratio β y media/σ del spread se estiman SOLO con datos pasados (ventana
    rodante que excluye el día t). Nada de ajustar β sobre toda la muestra y "backtestear".
  - spread_t = log(BTC)_t - β·log(ETH)_t ; z_t = (spread_t - μ_pasada)/σ_pasada.
  - Entrada |z|>z_in: z>0 (spread caro) → SHORT spread; z<0 → LONG spread. Salida cuando
    |z|<z_out (vuelve a la media) o stop temporal. Una posición a la vez (no solapa).
  - PnL en log-spread con β fijado en la entrada, neto de costo de DOS patas.

Rigor idéntico al resto: PF + Deflated Sharpe + block-bootstrap (CI de la media) +
CONTROL de entradas aleatorias (¿el timing por z supera entrar al azar?) + OOS + barrido.
Diagnóstico: half-life de reversión del spread. Sin dependencias nuevas (numpy/pandas).
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from training.backtest_swing_horizonte import _dsr  # noqa: E402

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-b2-pairs-btc-eth-2026-06.md")
COST_LEG_RT = 0.0015  # 0.15% round-trip por pata
COST_PAIR = 2 * COST_LEG_RT  # dos patas
VENTANAS = [60, 90]  # ventana de estimación de β y z (días)
Z_IN = [1.5, 2.0, 2.5]  # umbral de entrada
Z_OUT = 0.5  # salida (vuelta a la media)
H_MAX = 30  # stop temporal (días)
N_BOOT = 5000
N_CTRL = 5000
OOS_FRAC = 0.70
RNG = np.random.default_rng(7)


def _cargar():
    def _c(sym):
        d = pd.read_csv(BASE / "storage" / f"cripto_{sym}.csv", parse_dates=["timestamp"])
        return d.set_index("timestamp")["close"].astype(float)

    df = pd.concat([_c("BTCUSDT").rename("btc"), _c("ETHUSDT").rename("eth")], axis=1).dropna()
    df["lbtc"] = np.log(df["btc"])
    df["leth"] = np.log(df["eth"])
    return df


def _half_life(df):
    """Diagnóstico (full-sample, solo informativo): ¿el spread revierte? half-life en días."""
    b, a = np.polyfit(df["leth"].to_numpy(), df["lbtc"].to_numpy(), 1)
    sp = df["lbtc"].to_numpy() - (b * df["leth"].to_numpy() + a)
    dsp = np.diff(sp)
    lam = np.polyfit(sp[:-1], dsp, 1)[0]  # Δsp = c + λ·sp_lag ; reversión si λ<0
    if -2 < lam < 0:
        hl = -math.log(2) / math.log(1 + lam)
    else:
        hl = float("inf")
    return round(float(b), 3), round(float(lam), 5), round(float(hl), 1)


def _signals(df, W):
    lbtc = df["lbtc"].to_numpy()
    leth = df["leth"].to_numpy()
    n = len(df)
    z = np.full(n, np.nan)
    beta = np.full(n, np.nan)
    for t in range(W, n):
        x = leth[t - W : t]
        y = lbtc[t - W : t]  # SOLO pasado (excluye t)
        b, a = np.polyfit(x, y, 1)
        sp_past = y - (b * x + a)
        mu, sd = sp_past.mean(), sp_past.std(ddof=1)
        if sd > 0:
            sp_t = lbtc[t] - (b * leth[t] + a)
            z[t] = (sp_t - mu) / sd
            beta[t] = b
    return z, beta


def _simular(df, W, z_in, z_out, h_max):
    z, beta = _signals(df, W)
    lbtc = df["lbtc"].to_numpy()
    leth = df["leth"].to_numpy()
    fechas = df.index.to_numpy()
    n = len(df)
    trades = []
    i = W
    while i < n - 1:
        if not np.isnan(z[i]) and abs(z[i]) > z_in:
            direccion = -1 if z[i] > 0 else 1  # fade el spread
            be, lb_e, le_e = beta[i], lbtc[i], leth[i]
            j = i + 1
            while j < n:
                if np.isnan(z[j]):
                    j += 1
                    continue
                if abs(z[j]) < z_out or (j - i) >= h_max:
                    break
                j += 1
            j = min(j, n - 1)
            pnl_spread = (lbtc[j] - lb_e) - be * (leth[j] - le_e)
            ret = direccion * pnl_spread - COST_PAIR
            trades.append(
                {
                    "fecha": pd.Timestamp(fechas[i]),
                    "dir": int(direccion),
                    "dias": j - i,
                    "ret": float(ret),
                    "z_in": float(z[i]),
                }
            )
            i = j + 1
        else:
            i += 1
    return trades, z, beta


def _pf(p):
    g = p[p > 0].sum()
    q = -p[p <= 0].sum()
    return float(g / q) if q > 0 else None


def _block_boot(rets, block=5, iters=N_BOOT):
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


def _control(df, z, beta, n_trades, dias_medio, iters=N_CTRL):
    """Null: entrar en días AL AZAR (no por umbral), misma regla de fade y holding fijo."""
    lbtc = df["lbtc"].to_numpy()
    leth = df["leth"].to_numpy()
    validos = np.where(~np.isnan(z))[0]
    validos = validos[validos < len(df) - 1]
    h = max(1, int(round(dias_medio)))
    medias = np.empty(iters)
    for b in range(iters):
        ent = RNG.choice(validos, size=n_trades, replace=True)
        sal = np.minimum(ent + h, len(df) - 1)
        direccion = np.where(z[ent] > 0, -1, 1)
        pnl_spread = (lbtc[sal] - lbtc[ent]) - beta[ent] * (leth[sal] - leth[ent])
        r = direccion * pnl_spread - COST_PAIR
        medias[b] = r.mean()
    return medias


def _stats(trades, n_years, n_trials, df=None, z=None, beta=None, extra=False):
    if len(trades) < 10:
        return {"n": len(trades), "insuf": True}
    rets = np.array([t["ret"] for t in trades])
    dias = np.array([t["dias"] for t in trades])
    dirs = np.array([t["dir"] for t in trades])
    k = int(len(rets) * OOS_FRAC)
    tpa = len(rets) / n_years
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(tpa) if rets.std(ddof=1) > 0 else 0.0
    out = {
        "n": int(len(rets)),
        "wr": round(float(np.mean(rets > 0) * 100), 1),
        "avg_pct": round(float(rets.mean()) * 100, 3),
        "pf_neto": round(_pf(rets), 3) if _pf(rets) else None,
        "sharpe_anual": round(float(sharpe), 3),
        "dias_medio": round(float(dias.mean()), 1),
        "n_short_spread": int((dirs == -1).sum()),
        "n_long_spread": int((dirs == 1).sum()),
        "pf_is": round(_pf(rets[:k]), 3) if _pf(rets[:k]) else None,
        "pf_oos": round(_pf(rets[k:]), 3) if _pf(rets[k:]) else None,
        **_dsr(rets, n_trials),
    }
    if extra:
        lo, p_le0 = _block_boot(rets)
        out["boot_ci95_lo_pct"] = round(lo * 100, 4) if lo is not None else None
        out["boot_p_media_le0"] = round(p_le0, 4) if p_le0 is not None else None
        ctrl = _control(df, z, beta, len(rets), dias.mean())
        out["ctrl_media_pct"] = round(float(ctrl.mean()) * 100, 4)
        out["p_vs_aleatorio"] = round(float(np.mean(ctrl >= rets.mean())), 4)
    return out


def main():
    df = _cargar()
    n_years = max(1.0, (df.index[-1] - df.index[0]).days / 365.25)
    beta_d, lam, hl = _half_life(df)
    print(
        f"BTC-ETH: {len(df)} días | {df.index[0].date()} → {df.index[-1].date()} (~{n_years:.1f}a)"
    )
    print(
        f"Diagnóstico spread: β≈{beta_d}, λ={lam} ({'revierte' if lam < 0 else 'NO revierte'}), "
        f"half-life≈{hl}d | costo par {COST_PAIR * 100:.2f}% | market-neutral\n"
    )

    n_trials = len(VENTANAS) * len(Z_IN)
    print(f"{'W':>4}{'z_in':>6}{'N':>5}{'WR':>7}{'avg%':>8}{'PF':>7}{'DSR':>7}{'IS→OOS':>14}")
    print("-" * 60)
    barrido = []
    cache = {}
    for W in VENTANAS:
        for zin in Z_IN:
            trades, z, beta = _simular(df, W, zin, Z_OUT, H_MAX)
            cache[(W, zin)] = (trades, z, beta)
            s = _stats(trades, n_years, n_trials)
            s.update({"W": W, "z_in": zin})
            barrido.append(s)
            if s.get("insuf"):
                print(f"{W:>4}{zin:>6}{s['n']:>5}  (insuf)")
                continue
            print(
                f"{W:>4}{zin:>6}{s['n']:>5}{s['wr']:>6.1f}%{s['avg_pct']:>8.2f}"
                f"{str(s['pf_neto']):>7}{s['dsr']:>7}{f'{s["pf_is"]}→{s["pf_oos"]}':>14}"
            )

    cands = [
        s
        for s in barrido
        if not s.get("insuf")
        and s["n"] >= 20
        and s["pf_is"]
        and s["pf_oos"]
        and s["pf_is"] >= 1.0
        and s["pf_oos"] >= 1.0
    ]
    full = None
    if cands:
        pr = max(cands, key=lambda s: s["pf_neto"])
        trades, z, beta = cache[(pr["W"], pr["z_in"])]
        full = _stats(trades, n_years, n_trials, df=df, z=z, beta=beta, extra=True)
        full.update({"W": pr["W"], "z_in": pr["z_in"]})
        print(f"\n--- Principal W={pr['W']} z_in={pr['z_in']} → test completo ---")
        print(
            f"  N={full['n']} PF={full['pf_neto']} Sharpe={full['sharpe_anual']} DSR={full['dsr']}"
        )
        print(
            f"  BLOCK-BOOT media/trade CI95_lo={full['boot_ci95_lo_pct']}% p(media≤0)={full['boot_p_media_le0']}"
        )
        print(
            f"  CONTROL aleatorio: media azar={full['ctrl_media_pct']}% p(rule≤azar)={full['p_vs_aleatorio']}"
        )
        print(f"  OOS: PF {full['pf_is']}→{full['pf_oos']}")

    confirmado = bool(
        full
        and (full.get("boot_ci95_lo_pct") or -1) > 0
        and full.get("boot_p_media_le0", 1) < 0.05
        and full.get("p_vs_aleatorio", 1) < 0.05
        and full["pf_neto"]
        and full["pf_neto"] >= 1.10
        and full["dsr"] > 0.95
        and full["pf_is"] >= 1.0
        and full["pf_oos"] >= 1.0
    )
    if confirmado:
        ver = (
            f"EDGE MARKET-NEUTRAL CONFIRMADO — W={full['W']} z_in={full['z_in']}: PF {full['pf_neto']}, "
            f"DSR {full['dsr']}, CI95 media>0, supera azar (p={full['p_vs_aleatorio']}), OOS estable. "
            "Por fin algo que no es deriva. Siguiente: walk-forward + sizing + paper en IB."
        )
    else:
        razones = []
        if not full:
            razones.append("ninguna config con OOS estable")
        else:
            if full["dsr"] <= 0.95:
                razones.append(f"DSR {full['dsr']}≤0.95")
            if (full.get("boot_ci95_lo_pct") or -1) <= 0 or full.get("boot_p_media_le0", 1) >= 0.05:
                razones.append("CI bootstrap incluye 0")
            if full.get("p_vs_aleatorio", 1) >= 0.05:
                razones.append(f"no supera entradas aleatorias (p={full.get('p_vs_aleatorio')})")
            if not full["pf_neto"] or full["pf_neto"] < 1.10:
                razones.append(f"PF {full.get('pf_neto')}<1.10")
        ver = "Pairs BTC-ETH NO confirmado — " + "; ".join(razones) + ". Conclusión honesta."
    print(f"\n>>> VEREDICTO: {ver}")

    out = BASE / "storage" / "backtest_pairs.json"
    out.write_text(
        json.dumps(
            {
                "diagnostico": {"beta": beta_d, "lambda": lam, "half_life": hl},
                "costo_par": COST_PAIR,
                "barrido": barrido,
                "principal": full,
                "veredicto": ver,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    _nota(barrido, full, ver, len(df), n_years, beta_d, lam, hl)


def _nota(barrido, full, ver, n, n_years, beta_d, lam, hl):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {s['W']} | {s['z_in']} | {s['n']} | {s.get('wr', '-')} | {s.get('pf_neto', '-')} | "
        f"{s.get('dsr', '-')} | {s.get('pf_is', '-')}→{s.get('pf_oos', '-')} |"
        for s in barrido
        if not s.get("insuf")
    )
    extra = ""
    if full:
        extra = (
            f"\n## Principal W={full['W']} z_in={full['z_in']}\n"
            f"- N={full['n']}, PF={full['pf_neto']}, Sharpe={full['sharpe_anual']}, DSR={full['dsr']}\n"
            f"- Block-boot CI95_lo={full['boot_ci95_lo_pct']}%, p(media≤0)={full['boot_p_media_le0']}\n"
            f"- Control aleatorio media {full['ctrl_media_pct']}%, p(rule≤azar)={full['p_vs_aleatorio']}\n"
            f"- OOS PF {full['pf_is']}→{full['pf_oos']}\n"
        )
    VAULT_NOTE.write_text(
        f"""# Camino B.2 — Pairs BTC-ETH market-neutral (2026-06-17)

> Primer test MARKET-NEUTRAL: largo un activo / corto el otro → la deriva (que disfrazó
> todo lo direccional) se cancela por construcción. Anti-lookahead: β y z estimados solo
> con pasado. Sigue a [[camino-b-cripto-2026-06]]. Diagnóstico spread: β≈{beta_d}, λ={lam},
> half-life≈{hl}d. {n} días (~{n_years:.1f}a), costo par {COST_PAIR * 100:.2f}%.

| W | z_in | N | WR% | PF | DSR | IS→OOS |
|---|---|---|---|---|---|---|
{fil}
{extra}
## Veredicto: {ver}

> "Confirmado" exige: DSR>0.95 ∧ CI95 media>0 ∧ supera entradas aleatorias (p<0.05) ∧
> PF≥1.10 ∧ OOS≥1. Al ser market-neutral, un resultado positivo NO puede ser beta/deriva.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
