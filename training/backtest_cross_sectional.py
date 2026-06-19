"""
CAMINO B.3 (última tirada) — CROSS-SECTIONAL MOMENTUM/REVERSAL en cripto.

El de mayor respaldo académico y también market-neutral: en cada rebalanceo se RANKEA un
universo por su retorno pasado, se va LARGO el top / CORTO el bottom (equal-weight,
dólar-neutral). La beta del mercado se cancela (largo y corto a la vez) → si hay
rendimiento, es del ranking relativo, no de la deriva. No depende de que dos activos
cointegren (lo que mató al pairs).

Anti-lookahead: la señal en el rebalanceo t usa SOLO retorno pasado (t-L → t); el retorno
forward (t → t+R) es realizado después. Rebalanceo semanal (R=7d).

Dos hipótesis EXPLÍCITAS (ambas cuentan para la deflación DSR):
  - MOMENTUM: largo los de mayor retorno pasado.
  - REVERSAL: largo los de menor retorno pasado.
Lookbacks L ∈ {14,30,60}. → 6 configs (deflación honesta).

Rigor: PF + Deflated Sharpe + block-bootstrap (CI media) sobre el NETO; CONTROL de
canastas ALEATORIAS sobre el BRUTO (¿el ranking supera elegir al azar?) + OOS. Costo por
pata con turnover real. Sin deps nuevas. Reutiliza el descargador de backtest_cripto.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from training.backtest_cripto import _descargar  # noqa: E402
from training.backtest_swing_horizonte import _dsr  # noqa: E402

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-b3-cross-sectional-2026-06.md")
UNIVERSO = [
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "LTCUSDT",
    "XRPUSDT",
    "ADAUSDT",
    "EOSUSDT",
    "TRXUSDT",
    "XLMUSDT",
    "ETCUSDT",
    "NEOUSDT",
    "DASHUSDT",
    "ZECUSDT",
    "LINKUSDT",
    "IOTAUSDT",
    "ATOMUSDT",
    "VETUSDT",
    "ONTUSDT",
    "QTUMUSDT",
    "BATUSDT",
]
COST_LEG_RT = 0.0015  # 0.15% round-trip por pata
R = 7  # rebalanceo/holding (días)
LOOKBACKS = [14, 30, 60]
MIN_ACTIVOS = 6
N_BOOT = 5000
N_CTRL = 3000
OOS_FRAC = 0.70
RNG = np.random.default_rng(7)


def _matriz():
    closes = {}
    for s in UNIVERSO:
        try:
            closes[s] = _descargar(s)["close"]
        except Exception as e:
            print(f"  {s}: fallo ({e})")
    M = pd.concat(closes, axis=1).sort_index()
    M = M[~M.index.duplicated(keep="first")]
    return M


def _estructura(M, L):
    """Lista de (fwd_returns_validos, k) por rebalanceo — reutilizable por rule y control."""
    n = len(M)
    estr = []
    for ti in range(L, n - R, R):
        past = M.iloc[ti] / M.iloc[ti - L] - 1
        fwd = M.iloc[ti + R] / M.iloc[ti] - 1
        valid = past.notna() & fwd.notna()
        if valid.sum() < MIN_ACTIVOS:
            continue
        past, fwd = past[valid], fwd[valid]
        k = max(2, int(len(past) * 0.2))
        estr.append((M.index[ti], past, fwd, k))
    return estr


def _backtest(estr, direccion):
    gross, neto = [], []
    prev_l, prev_s = set(), set()
    for _, past, fwd, k in estr:
        score = past * direccion
        longs = list(score.nlargest(k).index)
        shorts = list(score.nsmallest(k).index)
        g = fwd[longs].mean() - fwd[shorts].mean()
        turn = (len(set(longs) ^ prev_l) / (2 * k) if prev_l else 1.0) + (
            len(set(shorts) ^ prev_s) / (2 * k) if prev_s else 1.0
        )
        cost = turn * COST_LEG_RT
        gross.append(g)
        neto.append(g - cost)
        prev_l, prev_s = set(longs), set(shorts)
    return np.array(gross), np.array(neto)


def _control(estr, iters=N_CTRL):
    """Null: canastas long/short ALEATORIAS (mismo k) cada rebalanceo. Bruto."""
    medias = np.empty(iters)
    fwds = [(fwd.to_numpy(), k) for _, _, fwd, k in estr]
    for b in range(iters):
        per = np.empty(len(fwds))
        for idx, (fwd, k) in enumerate(fwds):
            sel = RNG.permutation(len(fwd))
            per[idx] = fwd[sel[:k]].mean() - fwd[sel[k : 2 * k]].mean()
        medias[b] = per.mean()
    return medias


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


def _stats(nombre, L, gross, neto, n_years, n_trials, estr=None, extra=False):
    if len(neto) < 10:
        return {"nombre": nombre, "L": L, "n": len(neto), "insuf": True}
    k = int(len(neto) * OOS_FRAC)
    tpa = len(neto) / n_years
    sharpe = neto.mean() / neto.std(ddof=1) * math.sqrt(tpa) if neto.std(ddof=1) > 0 else 0.0
    out = {
        "nombre": nombre,
        "L": L,
        "n": int(len(neto)),
        "wr": round(float(np.mean(neto > 0) * 100), 1),
        "avg_neto_pct": round(float(neto.mean()) * 100, 3),
        "gross_pct": round(float(gross.mean()) * 100, 3),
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
        ctrl = _control(estr)
        out["ctrl_gross_media_pct"] = round(float(ctrl.mean()) * 100, 4)
        out["p_vs_aleatorio"] = round(float(np.mean(ctrl >= gross.mean())), 4)
    return out


def main():
    print("Descargando universo cripto (Binance público)...")
    M = _matriz()
    n_years = max(1.0, (M.index[-1] - M.index[0]).days / 365.25)
    print(
        f"\nUniverso: {M.shape[1]} activos | {len(M)} días | {M.index[0].date()} → "
        f"{M.index[-1].date()} (~{n_years:.1f}a) | rebalanceo {R}d | costo {COST_LEG_RT * 100:.2f}%/pata\n"
    )

    n_trials = len(LOOKBACKS) * 2
    print(
        f"  {'tipo':<9}{'L':>4}{'N':>5}{'WR':>7}{'gross%':>8}{'neto%':>8}{'PF':>7}{'DSR':>7}{'IS→OOS':>13}"
    )
    barrido = []
    cache = {}
    for L in LOOKBACKS:
        estr = _estructura(M, L)
        cache[L] = estr
        for nombre, d in (("momentum", 1), ("reversal", -1)):
            g, nt = _backtest(estr, d)
            s = _stats(nombre, L, g, nt, n_years, n_trials)
            barrido.append(s)
            if s.get("insuf"):
                print(f"  {nombre:<9}{L:>4}{s['n']:>5}  (insuf)")
                continue
            print(
                f"  {nombre:<9}{L:>4}{s['n']:>5}{s['wr']:>6.1f}%{s['gross_pct']:>8.2f}"
                f"{s['avg_neto_pct']:>8.2f}{str(s['pf_neto']):>7}{s['dsr']:>7}"
                f"{f'{s["pf_is"]}→{s["pf_oos"]}':>13}"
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
        and s["pf_neto"]
    ]
    full = None
    if cands:
        pr = max(cands, key=lambda s: s["pf_neto"])
        estr = cache[pr["L"]]
        g, nt = _backtest(estr, 1 if pr["nombre"] == "momentum" else -1)
        full = _stats(pr["nombre"], pr["L"], g, nt, n_years, n_trials, estr=estr, extra=True)
        print(f"\n--- Principal {full['nombre']} L={full['L']} → test completo ---")
        print(
            f"  N={full['n']} PF={full['pf_neto']} Sharpe={full['sharpe_anual']} DSR={full['dsr']}"
        )
        print(
            f"  BLOCK-BOOT media/período CI95_lo={full['boot_ci95_lo_pct']}% p(media≤0)={full['boot_p_media_le0']}"
        )
        print(
            f"  CONTROL canastas azar: bruto azar={full['ctrl_gross_media_pct']}% p(rule≤azar)={full['p_vs_aleatorio']}"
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
            f"CROSS-SECTIONAL CONFIRMADO — {full['nombre']} L={full['L']}: PF {full['pf_neto']}, "
            f"DSR {full['dsr']}, CI95 media>0, supera canastas aleatorias (p={full['p_vs_aleatorio']}), "
            "OOS estable. EDGE real market-neutral. Siguiente: walk-forward + sizing + paper."
        )
    else:
        rs = []
        if not full:
            rs.append("ninguna config con OOS estable")
        else:
            if full["dsr"] <= 0.95:
                rs.append(f"DSR {full['dsr']}≤0.95")
            if (full.get("boot_ci95_lo_pct") or -1) <= 0 or full.get("boot_p_media_le0", 1) >= 0.05:
                rs.append("CI bootstrap incluye 0")
            if full.get("p_vs_aleatorio", 1) >= 0.05:
                rs.append(f"no supera canastas aleatorias (p={full.get('p_vs_aleatorio')})")
            if not full["pf_neto"] or full["pf_neto"] < 1.10:
                rs.append(f"PF {full.get('pf_neto')}<1.10")
        ver = "Cross-sectional NO confirmado — " + "; ".join(rs) + ". Conclusión honesta (5ª→6ª)."
    print(f"\n>>> VEREDICTO: {ver}")

    out = BASE / "storage" / "backtest_cross_sectional.json"
    out.write_text(
        json.dumps(
            {
                "universo": list(M.columns.map(lambda c: c[0] if isinstance(c, tuple) else c)),
                "n_activos": M.shape[1],
                "rebalanceo": R,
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
    _nota(barrido, full, ver, M.shape[1], n_years)


def _nota(barrido, full, ver, n_act, n_years):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {s['nombre']} | {s['L']} | {s['n']} | {s.get('wr', '-')} | "
        f"{s.get('gross_pct', '-')} | {s.get('pf_neto', '-')} | {s.get('dsr', '-')} | "
        f"{s.get('pf_is', '-')}→{s.get('pf_oos', '-')} |"
        for s in barrido
        if not s.get("insuf")
    )
    extra = ""
    if full:
        extra = (
            f"\n## Principal {full['nombre']} L={full['L']}\n"
            f"- N={full['n']}, PF={full['pf_neto']}, Sharpe={full['sharpe_anual']}, DSR={full['dsr']}\n"
            f"- Block-boot CI95_lo={full['boot_ci95_lo_pct']}%, p(media≤0)={full['boot_p_media_le0']}\n"
            f"- Control canastas azar: bruto {full['ctrl_gross_media_pct']}%, p(rule≤azar)={full['p_vs_aleatorio']}\n"
            f"- OOS PF {full['pf_is']}→{full['pf_oos']}\n"
        )
    VAULT_NOTE.write_text(
        f"""# Camino B.3 — Cross-sectional momentum/reversal cripto (2026-06-17)

> Última tirada de la búsqueda de alpha. Market-neutral por ranking (largo top/corto bottom
> de {n_act} criptos), rebalanceo {R}d, anti-lookahead. Sigue a [[camino-b2-pairs-btc-eth-2026-06]].
> Control clave: canastas ALEATORIAS (¿el ranking supera al azar?). ~{n_years:.1f} años.

| tipo | L | N | WR% | bruto% | PF neto | DSR | IS→OOS |
|---|---|---|---|---|---|---|---|
{fil}
{extra}
## Veredicto: {ver}

> "Confirmado" exige: DSR>0.95 ∧ CI95 media>0 ∧ supera canastas aleatorias (p<0.05) ∧
> PF≥1.10 ∧ OOS≥1. Si NO → acordado reconvertir el proyecto a motor de I+D/validación;
> el harness honesto es el activo real. Ver [[project_redireccion_market_neutral]].
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
