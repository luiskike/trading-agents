"""
CAMINO B — ¿El edge direccional sobrevive en un mercado MENOS eficiente (cripto)?

El NQ negó alpha direccional a todo horizonte (intradía: costo lo borra; swing: era
deriva disfrazada, no supera al azar). Hipótesis: cripto (BTC/ETH perps) es
estructuralmente menos eficiente (24/7, más retail, menos arbitraje institucional),
así que momentum/reversión sobre OHLCV podrían sí tener edge.

Mismo arsenal de rigor que en NQ, pero en unidades correctas para cripto:
  - PnL en RETORNOS (%) en vez de $/punto (el precio varía 50× en 7 años).
  - Costo round-trip realista de perp retail (taker+slippage), no $3 MNQ.
  - Test SWING: IC (Spearman) + cartera por deciles NETA + Deflated SR + permutación + OOS.
  - Test REVERSIÓN potenciado: fade |z|>U, salida a la media o stop temporal, una
    posición a la vez, block-bootstrap + control de entradas aleatorias + long/short.

Datos: daily klines gratis del endpoint público de Binance (sin API key).
Reutiliza _spearman y _dsr (puros) de backtest_swing_horizonte. Sin deps nuevas.
"""

import json
import math
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from training.backtest_swing_horizonte import _dsr, _spearman  # noqa: E402  (puros)

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-b-cripto-2026-06.md")
SIMBOLOS = ["BTCUSDT", "ETHUSDT"]
COSTO_PCT = 0.0015  # 0.15% round-trip (taker ~0.05%/lado + slippage). Funding NO modelado.
HORIZONTES = [1, 3, 5]  # swing (días)
UMBRALES = [1.5, 2.0, 2.5]  # reversión |z|
H_MAX = [5, 10, 15]
N_PERM = 2000
N_BOOT = 5000
N_CTRL = 5000
OOS_FRAC = 0.70
RNG = np.random.default_rng(7)
BASES_URL = ["https://data-api.binance.vision", "https://api.binance.com"]


# ---------- descarga ----------
def _descargar(symbol: str) -> pd.DataFrame:
    cache = BASE / "storage" / f"cripto_{symbol}.csv"
    if cache.exists():
        d = pd.read_csv(cache, parse_dates=["timestamp"])
        print(f"  {symbol}: {len(d)} días (cache)")
        return d.set_index("timestamp")
    start = int(datetime(2017, 8, 17, tzinfo=UTC).timestamp() * 1000)
    rows = []
    while True:
        data = None
        for b in BASES_URL:
            url = f"{b}/api/v3/klines?symbol={symbol}&interval=1d&startTime={start}&limit=1000"
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    data = json.load(r)
                break
            except Exception as e:
                last_err = e
                continue
        if data is None:
            raise RuntimeError(f"No se pudo descargar {symbol}: {last_err}")
        if not data:
            break
        rows.extend(data)
        if len(data) < 1000:
            break
        start = data[-1][0] + 86_400_000
        time.sleep(0.2)
    df = pd.DataFrame(
        rows,
        columns=[
            "openTime",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "closeTime",
            "qav",
            "trades",
            "tbav",
            "tqav",
            "ignore",
        ],
    )
    df["timestamp"] = pd.to_datetime(df["openTime"], unit="ms", utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = df[c].astype(float)
    df = df[["timestamp", "open", "high", "low", "close", "volume"]].drop_duplicates("timestamp")
    df.to_csv(cache, index=False)
    print(f"  {symbol}: {len(df)} días descargados → {cache.name}")
    return df.set_index("timestamp")


# ---------- features ----------
def _features(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily.copy()
    c = d["close"]
    for L in (5, 20):
        ret = c.pct_change(L)
        d[f"mom{L}_z"] = (ret - ret.rolling(120).mean()) / ret.rolling(120).std()
    sma, sd = c.rolling(20).mean(), c.rolling(20).std()
    d["mrev_z"] = (c - sma) / sd
    return d


def _pf(p):
    g = p[p > 0].sum()
    q = -p[p <= 0].sum()
    return float(g / q) if q > 0 else None


# ---------- TEST SWING (IC + deciles + DSR + permutación) en retornos ----------
def _muestreo(daily, col, H):
    c = daily["close"]
    fwd = c.shift(-H) / c - 1.0  # retorno forward (fracción)
    sub = daily.copy()
    sub["fwd"] = fwd
    sub = sub.iloc[::H]
    sub = sub[sub[col].notna() & sub["fwd"].notna()]
    return sub[col].to_numpy(), sub["fwd"].to_numpy()


def _swing_eval(nombre, H, feat, fwd, n_years, n_trials, rng):
    ic = _spearman(feat, fwd)
    direccion = 1 if ic >= 0 else -1
    q = pd.qcut(pd.Series(feat), 10, labels=False, duplicates="drop").to_numpy()
    top = fwd[q == np.nanmax(q)]
    bot = fwd[q == 0]
    pnl = np.concatenate([top * direccion - COSTO_PCT, bot * -direccion - COSTO_PCT])
    pf = _pf(pnl)
    tpa = len(pnl) / n_years
    sharpe = pnl.mean() / pnl.std(ddof=1) * math.sqrt(tpa) if pnl.std(ddof=1) > 0 else 0.0
    dsr = _dsr(pnl, n_trials)
    obs = abs(ic)
    perm = np.array([abs(_spearman(rng.permutation(feat), fwd)) for _ in range(N_PERM)])
    p_perm = (np.sum(perm >= obs) + 1) / (N_PERM + 1)
    k = int(len(feat) * OOS_FRAC)
    pf_is = (
        _pf(np.concatenate([(fwd[:k][q[:k] == np.nanmax(q)] * direccion - COSTO_PCT)]))
        if False
        else None
    )

    # OOS simple por IC y PF en deciles del subperiodo
    def _pf_periodo(f, fw):
        if len(f) < 50:
            return None
        qq = pd.qcut(pd.Series(f), 10, labels=False, duplicates="drop").to_numpy()
        pp = np.concatenate(
            [fw[qq == np.nanmax(qq)] * direccion - COSTO_PCT, fw[qq == 0] * -direccion - COSTO_PCT]
        )
        return _pf(pp)

    pf_is = _pf_periodo(feat[:k], fwd[:k])
    pf_oos = _pf_periodo(feat[k:], fwd[k:])
    return {
        "feature": nombre,
        "H": H,
        "IC": round(ic, 4),
        "p_perm": round(float(p_perm), 4),
        "n": int(len(pnl)),
        "pf_neto": round(pf, 3) if pf else None,
        "avg_neto_pct": round(float(pnl.mean()) * 100, 3),
        "sharpe_anual": round(float(sharpe), 3),
        **dsr,
        "pf_is": round(pf_is, 3) if pf_is else None,
        "pf_oos": round(pf_oos, 3) if pf_oos else None,
    }


# ---------- TEST REVERSIÓN potenciado en retornos ----------
def _simular(daily, umbral, h_max):
    c = daily["close"].to_numpy()
    z = daily["z"].to_numpy()
    fechas = daily.index.to_numpy()
    n = len(c)
    trades = []
    i = 0
    while i < n - 1:
        if abs(z[i]) > umbral:
            direccion = -1 if z[i] > 0 else 1
            j = i + 1
            while j < n:
                revirtio = (z[j] <= 0) if direccion == -1 else (z[j] >= 0)
                if revirtio or (j - i) >= h_max:
                    break
                j += 1
            j = min(j, n - 1)
            ret = (c[j] / c[i] - 1.0) * direccion - COSTO_PCT
            trades.append(
                {"fecha": pd.Timestamp(fechas[i]), "dir": direccion, "dias": j - i, "ret": ret}
            )
            i = j + 1
        else:
            i += 1
    return trades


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
    lo = float(np.percentile(medias, 2.5))
    return lo, float(np.mean(medias <= 0))


def _control(daily, n_trades, dias_medio, frac_long, iters=N_CTRL):
    c = daily["close"].to_numpy()
    n = len(c)
    h = max(1, int(round(dias_medio)))
    medias = np.empty(iters)
    for b in range(iters):
        ent = RNG.integers(0, n - h, size=n_trades)
        dirs = np.where(RNG.random(n_trades) < frac_long, 1, -1)
        r = (c[ent + h] / c[ent] - 1.0) * dirs - COSTO_PCT
        medias[b] = r.mean()
    return medias


def _rev_stats(trades, daily, run_extra=False):
    if len(trades) < 10:
        return {"n": len(trades), "insuf": True}
    rets = np.array([t["ret"] for t in trades])
    dirs = np.array([t["dir"] for t in trades])
    dias = np.array([t["dias"] for t in trades])
    longs, shorts = rets[dirs == 1], rets[dirs == -1]
    k = int(len(rets) * OOS_FRAC)
    out = {
        "n": int(len(rets)),
        "wr": round(float(np.mean(rets > 0) * 100), 1),
        "avg_pct": round(float(rets.mean()) * 100, 3),
        "pf_neto": round(_pf(rets), 3) if _pf(rets) else None,
        "dias_medio": round(float(dias.mean()), 1),
        "n_long": int((dirs == 1).sum()),
        "pf_long": round(_pf(longs), 3) if len(longs) and _pf(longs) else None,
        "n_short": int((dirs == -1).sum()),
        "pf_short": round(_pf(shorts), 3) if len(shorts) and _pf(shorts) else None,
        "pf_is": round(_pf(rets[:k]), 3) if k > 50 and _pf(rets[:k]) else None,
        "pf_oos": round(_pf(rets[k:]), 3) if len(rets) - k > 50 and _pf(rets[k:]) else None,
    }
    if run_extra:
        lo, p_le0 = _block_boot(rets)
        out["boot_ci95_lo_pct"] = round(lo * 100, 3) if lo is not None else None
        out["boot_p_media_le0"] = round(p_le0, 4) if p_le0 is not None else None
        ctrl = _control(daily, len(rets), dias.mean(), (dirs == 1).mean())
        out["ctrl_media_pct"] = round(float(ctrl.mean()) * 100, 3)
        out["p_vs_aleatorio"] = round(float(np.mean(ctrl >= rets.mean())), 4)
    return out


# ---------- orquestación por activo ----------
def _analizar(symbol, daily):
    daily = _features(daily)
    c = daily["close"]
    daily["z"] = (c - c.rolling(20).mean()) / c.rolling(20).std()
    daily = daily.dropna(subset=["mom5_z", "mom20_z", "mrev_z", "z"])
    n_years = max(1.0, (daily.index[-1] - daily.index[0]).days / 365.25)
    print(
        f"\n{'=' * 72}\n{symbol}: {len(daily)} días | {daily.index[0].date()} → "
        f"{daily.index[-1].date()} (~{n_years:.1f}a) | costo {COSTO_PCT * 100:.2f}% RT\n{'=' * 72}"
    )

    # --- SWING ---
    feats = ["mom5_z", "mom20_z", "mrev_z"]
    n_trials = len(feats) * len(HORIZONTES) * 2
    rng = np.random.default_rng(42)
    swing = []
    print("SWING (IC + deciles NETO + DSR + permutación + OOS):")
    print(f"  {'feat':<8}{'H':>3}{'IC':>9}{'p_perm':>8}{'PF':>7}{'DSR':>7}{'IS→OOS':>14}")
    for nombre in feats:
        for H in HORIZONTES:
            f, fwd = _muestreo(daily, nombre, H)
            if len(f) < 60:
                continue
            r = _swing_eval(nombre, H, f, fwd, n_years, n_trials, rng)
            swing.append(r)
            print(
                f"  {nombre:<8}{H:>3}{r['IC']:>+9.4f}{r['p_perm']:>8}{str(r['pf_neto']):>7}"
                f"{r['dsr']:>7}{f'{r["pf_is"]}→{r["pf_oos"]}':>14}"
            )
    swing_ok = [
        r
        for r in swing
        if r["dsr"] > 0.95
        and r["p_perm"] < 0.05
        and r["pf_neto"]
        and r["pf_neto"] >= 1.10
        and r["pf_is"]
        and r["pf_oos"]
        and r["pf_is"] >= 1.0
        and r["pf_oos"] >= 1.0
    ]

    # --- REVERSIÓN ---
    print("\nREVERSIÓN (fade |z|>U, salida media/stop):")
    print(f"  {'U':>4}{'Hmax':>6}{'N':>5}{'PF':>7}{'PFlong':>8}{'PFshort':>9}{'IS→OOS':>14}")
    barrido = []
    for u in UMBRALES:
        for h in H_MAX:
            s = _rev_stats(_simular(daily, u, h), daily)
            s.update({"umbral": u, "h_max": h})
            barrido.append(s)
            if s.get("insuf"):
                print(f"  {u:>4}{h:>6}{s['n']:>5}  (insuf)")
                continue
            print(
                f"  {u:>4}{h:>6}{s['n']:>5}{str(s['pf_neto']):>7}{str(s['pf_long']):>8}"
                f"{str(s['pf_short']):>9}{f'{s["pf_is"]}→{s["pf_oos"]}':>14}"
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
    rev_full = None
    if cands:
        pr = max(cands, key=lambda s: s["pf_neto"])
        rev_full = _rev_stats(_simular(daily, pr["umbral"], pr["h_max"]), daily, run_extra=True)
        rev_full.update({"umbral": pr["umbral"], "h_max": pr["h_max"]})
        print(
            f"  → principal U={pr['umbral']} Hmax={pr['h_max']}: PF={rev_full['pf_neto']} "
            f"long={rev_full['pf_long']} short={rev_full['pf_short']}"
        )
        print(
            f"    block-boot CI95_lo={rev_full['boot_ci95_lo_pct']}% p(media≤0)={rev_full['boot_p_media_le0']} | "
            f"control p(rule≤azar)={rev_full['p_vs_aleatorio']}"
        )

    rev_ok = bool(
        rev_full
        and rev_full.get("boot_p_media_le0", 1) < 0.05
        and (rev_full.get("boot_ci95_lo_pct") or -1) > 0
        and rev_full.get("p_vs_aleatorio", 1) < 0.05
        and rev_full["pf_neto"]
        and rev_full["pf_neto"] >= 1.10
        and rev_full["pf_long"]
        and rev_full["pf_short"]
        and rev_full["pf_long"] >= 1.0
        and rev_full["pf_short"] >= 1.0
    )

    if swing_ok or rev_ok:
        ver = f"{symbol}: HAY EDGE — " + (
            ", ".join(
                f"swing {r['feature']}@{r['H']}d(PF{r['pf_neto']},DSR{r['dsr']})" for r in swing_ok
            )
            + ("; " if swing_ok and rev_ok else "")
            + (
                f"reversión U={rev_full['umbral']}(PF{rev_full['pf_neto']}, supera azar p={rev_full['p_vs_aleatorio']})"
                if rev_ok
                else ""
            )
        )
    else:
        ver = (
            f"{symbol}: SIN edge confirmado — swing no pasa DSR/permutación; "
            + (
                "reversión tampoco supera azar/ambos lados"
                if rev_full
                else "reversión sin OOS estable"
            )
            + "."
        )
    print(f"\n>>> {ver}")
    return {
        "symbol": symbol,
        "n_years": round(n_years, 2),
        "swing": swing,
        "reversion_barrido": barrido,
        "reversion_principal": rev_full,
        "veredicto": ver,
    }


def main():
    print("Descargando daily klines (Binance público)...")
    resultados = []
    for sym in SIMBOLOS:
        daily = _descargar(sym)
        resultados.append(_analizar(sym, daily))
    out = BASE / "storage" / "backtest_cripto.json"
    out.write_text(
        json.dumps(
            {"costo_pct": COSTO_PCT, "resultados": resultados}, indent=2, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {out}")
    _nota(resultados)


def _nota(resultados):
    if not VAULT_NOTE.parent.exists():
        return
    bloques = []
    for r in resultados:
        sw = "\n".join(
            f"| {s['feature']} | {s['H']}d | {s['IC']:+.4f} | {s['p_perm']} | "
            f"{s['pf_neto']} | {s['dsr']} | {s['pf_is']}→{s['pf_oos']} |"
            for s in r["swing"]
        )
        bloques.append(
            f"### {r['symbol']} (~{r['n_years']}a)\n"
            f"| feat | H | IC | p_perm | PF | DSR | IS→OOS |\n|---|---|---|---|---|---|---|\n{sw}\n"
            f"\n**Veredicto:** {r['veredicto']}\n"
        )
    VAULT_NOTE.write_text(
        f"""# Camino B — ¿edge direccional en cripto? (2026-06-17)

> Mismo arsenal que en NQ (IC+deciles+DSR+permutación+block-bootstrap+control de azar)
> pero en RETORNOS y con costo de perp retail ({COSTO_PCT * 100:.2f}% RT, funding NO modelado).
> Sigue a [[camino-a2-reversion-potenciado-2026-06]]. Daily Binance público.

{chr(10).join(bloques)}

> "HAY EDGE" exige swing: DSR>0.95 ∧ p_perm<0.05 ∧ PF≥1.10 ∧ OOS≥1; o reversión:
> CI95 media>0 ∧ supera azar (p<0.05) ∧ PF≥1.10 ∧ ambos lados≥1. Funding y liquidación
> NO modelados → si pasa, re-escrutar antes de creer.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
