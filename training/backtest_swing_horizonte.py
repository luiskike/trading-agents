"""
CAMINO A — ¿El edge sobrevive en horizonte SWING/OVERNIGHT (días) en vez de intradía?

Diagnóstico raíz del proyecto: la señal por trade (IC ~0.01, move pequeño) era MENOR
que el costo por trade (~$3 RT) → PF real 0.99. En intradía haces muchos trades y el
costo manda. Hipótesis del Camino A: las MISMAS familias de señal (momentum, reversión)
sobre un horizonte de varios días mueven mucho más por trade, así que el costo fijo de
$3 se amortiza y la desigualdad `señal < costo` podría darse la vuelta.

Reutiliza la maquinaria EXACTA de experimento_volumen_vwap.py:
  - IC (Spearman) feature vs retorno forward
  - Cartera por deciles (long top / short bottom en la dirección del IC), NETA de costos
  - Deflated Sharpe Ratio (deflactado por nº de configs probadas) + permutación
Añade, al estilo de evaluar_regimenes_edge.py:
  - Split out-of-sample temporal (70/30) para ver si el edge es estable
  - Métrica de AMORTIZACIÓN: move medio por trade ($) vs costo ($3) — el núcleo de la tesis

Construye barras DIARIAS RTH (09:30–16:00 ET) desde las barras 1m. Entrada al cierre,
salida H días después al cierre (mantiene overnight: válido en etapa de recopilación,
modo aprendizaje overnight=true; NO apto Apex real). Muestreo NO solapado (cada H días).
Sin dependencias nuevas (pandas+numpy+statistics).
"""

import glob
import json
import math
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-a-swing-horizonte-2026-06.md")

HORIZONTES = [1, 3, 5]  # días de holding
COSTO_RT = 3.0  # $/round-trip MNQ (idéntico al harness intradía)
VALOR_PUNTO = 2.0  # $/punto MNQ
RTH_INI, RTH_FIN = "09:30", "16:00"
GAMMA = 0.5772156649
Z = NormalDist()
FEATURES = ["mom5_z", "mom20_z", "mrev_z"]
N_TRIALS = len(FEATURES) * len(HORIZONTES) * 2  # deflación DSR honesta (18 configs)
N_PERM = 2000
OOS_FRAC = 0.70  # primer 70% in-sample, último 30% out-of-sample


# ---------- carga y construcción de barras diarias ----------
def _barras_diarias(csv: str) -> pd.DataFrame:
    d = pd.read_csv(csv)
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True).dt.tz_convert("America/New_York")
    d = d.set_index("timestamp").sort_index()
    rth = d.between_time(RTH_INI, RTH_FIN)
    if rth.empty:
        return pd.DataFrame()
    g = rth.groupby(rth.index.date)
    daily = pd.DataFrame(
        {
            "open": g["open"].first(),
            "high": g["high"].max(),
            "low": g["low"].min(),
            "close": g["close"].last(),
            "volume": g["volume"].sum(),
        }
    )
    daily.index = pd.to_datetime(daily.index)
    return daily


def _construir_features(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily.copy()
    c = d["close"]
    # momentum (retorno pasado L días), z-score rolling 120d → señal de tendencia
    for L in (5, 20):
        ret = c.pct_change(L)
        d[f"mom{L}_z"] = (ret - ret.rolling(120).mean()) / ret.rolling(120).std()
    # reversión: desviación del cierre vs SMA20 en unidades de sigma (extensión)
    sma, sd = c.rolling(20).mean(), c.rolling(20).std()
    d["mrev_z"] = (c - sma) / sd
    return d


# ---------- rigor (idéntico a experimento_volumen_vwap.py) ----------
def _spearman(x, y):
    rx = pd.Series(x).rank().to_numpy()
    ry = pd.Series(y).rank().to_numpy()
    return float(np.corrcoef(rx, ry)[0, 1])


def _dsr(returns: np.ndarray, n_trials: int) -> dict:
    r = returns[~np.isnan(returns)]
    n = len(r)
    if n < 10:
        return {"sr_portrade": 0.0, "sr_star": 0.0, "dsr": 0.0}
    m = r.mean()
    s = r.std(ddof=1)
    sr = m / s if s > 0 else 0.0
    skew = float(((r - m) ** 3).mean() / s**3) if s > 0 else 0.0
    kurt = float(((r - m) ** 4).mean() / s**4) if s > 0 else 3.0
    var_sr = 1.0 / (n - 1)
    sr_star = math.sqrt(var_sr) * (
        (1 - GAMMA) * Z.inv_cdf(1 - 1.0 / n_trials)
        + GAMMA * Z.inv_cdf(1 - 1.0 / (n_trials * math.e))
    )
    denom = math.sqrt(max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    dsr = Z.cdf((sr - sr_star) * math.sqrt(n - 1) / denom)
    return {"sr_portrade": round(sr, 4), "sr_star": round(sr_star, 4), "dsr": round(float(dsr), 4)}


def _cartera_neta(feat, fwd_pts, direccion):
    """Deciles: long top / short bottom en la dirección del IC. PnL NETO en $."""
    q = pd.qcut(pd.Series(feat), 10, labels=False, duplicates="drop")
    q = q.to_numpy()
    top = fwd_pts[q == np.nanmax(q)]
    bot = fwd_pts[q == 0]
    pnl_top = (top * direccion) * VALOR_PUNTO - COSTO_RT
    pnl_bot = (bot * -direccion) * VALOR_PUNTO - COSTO_RT
    return np.concatenate([pnl_top, pnl_bot])


def _pf(pnl):
    g = pnl[pnl > 0].sum()
    p = -pnl[pnl <= 0].sum()
    return float(g / p) if p > 0 else None


def _evaluar(nombre, H, feat_full, fwd_full, n_years, rng):
    """feat_full/fwd_full ya muestreados no-solapados para este horizonte."""
    ic = _spearman(feat_full, fwd_full)
    direccion = 1 if ic >= 0 else -1
    pnl = _cartera_neta(feat_full, fwd_full, direccion)
    pf = _pf(pnl)
    # sharpe anual: trades/año = len(pnl)/n_years
    trades_por_anio = len(pnl) / n_years
    sharpe_anual = (
        pnl.mean() / pnl.std(ddof=1) * math.sqrt(trades_por_anio) if pnl.std(ddof=1) > 0 else 0.0
    )
    dsr = _dsr(pnl, N_TRIALS)
    # permutación sobre el IC
    obs = abs(ic)
    perm = np.array([abs(_spearman(rng.permutation(feat_full), fwd_full)) for _ in range(N_PERM)])
    p_perm = (np.sum(perm >= obs) + 1) / (N_PERM + 1)
    # amortización: move bruto medio por trade ($) vs costo
    move_bruto_medio = float(np.abs(fwd_full).mean() * VALOR_PUNTO)
    # out-of-sample temporal (ya en orden cronológico)
    n = len(feat_full)
    k = int(n * OOS_FRAC)
    ic_is = _spearman(feat_full[:k], fwd_full[:k]) if k > 20 else None
    ic_oos = _spearman(feat_full[k:], fwd_full[k:]) if n - k > 20 else None
    pf_is = _pf(_cartera_neta(feat_full[:k], fwd_full[:k], direccion)) if k > 50 else None
    pf_oos = _pf(_cartera_neta(feat_full[k:], fwd_full[k:], direccion)) if n - k > 50 else None
    return {
        "feature": nombre,
        "horizonte_dias": H,
        "IC": round(ic, 4),
        "p_permutacion_IC": round(float(p_perm), 4),
        "n_trades": int(len(pnl)),
        "pf_neto": round(pf, 3) if pf else None,
        "avg_neto_$": round(float(pnl.mean()), 2),
        "move_bruto_medio_$": round(move_bruto_medio, 1),
        "costo_$": COSTO_RT,
        "ratio_costo_vs_move": round(COSTO_RT / move_bruto_medio, 3) if move_bruto_medio else None,
        "sharpe_anual": round(float(sharpe_anual), 3),
        **dsr,
        "IC_is": round(ic_is, 4) if ic_is is not None else None,
        "IC_oos": round(ic_oos, 4) if ic_oos is not None else None,
        "pf_is": round(pf_is, 3) if pf_is else None,
        "pf_oos": round(pf_oos, 3) if pf_oos else None,
    }


def _muestreo_no_solapado(daily: pd.DataFrame, feat_col, H):
    """Retorno forward a H días + submuestreo cada H filas (no solapado)."""
    c = daily["close"]
    fwd = c.shift(-H) - c
    sub = daily.copy()
    sub["fwd"] = fwd
    sub = sub.iloc[::H]  # no solapado
    sub = sub[sub[feat_col].notna() & sub["fwd"].notna()]
    return sub[feat_col].to_numpy(), sub["fwd"].to_numpy()


def main():
    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    print(f"Construyendo barras diarias RTH desde {len(csvs)} años de 1m...")
    diarias = []
    for csv in csvs:
        b = _barras_diarias(csv)
        diarias.append(b)
        print(f"  {Path(csv).name}: {len(b)} días")
    daily = pd.concat(diarias).sort_index()
    daily = daily[~daily.index.duplicated(keep="first")]
    daily = _construir_features(daily)
    n_years = max(1, (daily.index[-1] - daily.index[0]).days / 365.25)
    print(
        f"\nTotal días: {len(daily)} | {daily.index[0].date()} → {daily.index[-1].date()} "
        f"(~{n_years:.1f} años) | NETO ${COSTO_RT}/RT | overnight=SÍ\n"
    )

    rng = np.random.default_rng(42)
    filas = []
    for nombre in FEATURES:
        for H in HORIZONTES:
            feat, fwd = _muestreo_no_solapado(daily, nombre, H)
            if len(feat) < 60:
                continue
            r = _evaluar(nombre, H, feat, fwd, n_years, rng)
            filas.append(r)
            signif = "SIGNIF" if (r["dsr"] > 0.95 and r["p_permutacion_IC"] < 0.05) else "no"
            print(f"=== {nombre}  H={H}d ===")
            print(
                f"  IC={r['IC']:+.4f} (p_perm={r['p_permutacion_IC']}) | "
                f"n={r['n_trades']} PF_neto={r['pf_neto']} avg=${r['avg_neto_$']}"
            )
            print(
                f"  AMORTIZACIÓN: move bruto medio ${r['move_bruto_medio_$']} vs costo "
                f"${COSTO_RT} → costo/move={r['ratio_costo_vs_move']}"
            )
            print(
                f"  Sharpe_anual={r['sharpe_anual']} | DEFLATED_SR={r['dsr']} (SR*={r['sr_star']}) "
                f"→ {signif}"
            )
            print(f"  OOS: IC {r['IC_is']}→{r['IC_oos']} | PF {r['pf_is']}→{r['pf_oos']}\n")

    # veredicto: exige edge robusto Y económico Y estable OOS
    def _ok(r):
        return (
            r["dsr"] > 0.95
            and r["p_permutacion_IC"] < 0.05
            and r["pf_neto"]
            and r["pf_neto"] >= 1.10
            and r["pf_is"]
            and r["pf_oos"]
            and r["pf_is"] >= 1.0
            and r["pf_oos"] >= 1.0
        )

    ganadores = [r for r in filas if _ok(r)]
    if ganadores:
        ver = (
            f"SE DA LA VUELTA — {len(ganadores)} config(s) con edge neto robusto y "
            f"estable OOS en swing: "
            + ", ".join(
                f"{r['feature']}@{r['horizonte_dias']}d(PF{r['pf_neto']})" for r in ganadores
            )
        )
    else:
        # ¿al menos la amortización mejoró el problema de costo?
        mejor_ratio = min(
            (r["ratio_costo_vs_move"] for r in filas if r["ratio_costo_vs_move"]), default=None
        )
        ver = (
            "NO se da la vuelta — ninguna config supera DSR+permutación+PF≥1.10+OOS. "
            f"La amortización del costo SÍ mejora (costo/move baja hasta {mejor_ratio} "
            "vs ~1+ intradía) pero el edge de dirección sigue sin existir neto. "
            "Conclusión honesta: el límite no es el costo, es la AUSENCIA de señal en NQ → "
            "toca Camino B (mercado menos eficiente)."
        )
    print(f">>> VEREDICTO: {ver}")

    out = BASE / "storage" / "backtest_swing_horizonte.json"
    out.write_text(
        json.dumps(
            {
                "dias": len(daily),
                "anios": round(n_years, 2),
                "horizontes": HORIZONTES,
                "n_trials_dsr": N_TRIALS,
                "costo_rt": COSTO_RT,
                "configs": filas,
                "veredicto": ver,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    _nota(filas, ver, len(daily), n_years)


def _nota(filas, ver, n_dias, n_years):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {r['feature']} | {r['horizonte_dias']}d | {r['IC']:+.4f} | {r['p_permutacion_IC']} | "
        f"{r['move_bruto_medio_$']} | {r['ratio_costo_vs_move']} | {r['pf_neto']} | "
        f"{r['dsr']} | {r['pf_is']}→{r['pf_oos']} |"
        for r in filas
    )
    VAULT_NOTE.write_text(
        f"""# Camino A — ¿el edge sobrevive en horizonte SWING? (2026-06-17)

> Test de la causa raíz del proyecto: el costo (~$3 RT) se comía la señal intradía
> (IC ~0.01) → PF real 0.99. ¿Y si las mismas familias de señal operan en horizonte
> de **días** en vez de minutos, para amortizar el costo? Mismo rigor que
> [[experimento-volumen-vwap-2026-06]]: IC + deciles NETO + Deflated SR + permutación
> + split OOS. Barras diarias RTH, {n_dias} días (~{n_years:.1f} años), overnight=sí.

| Feature | H | IC | p_perm | Move bruto $ | costo/move | PF neto | Deflated SR | PF IS→OOS |
|---|---|---|---|---|---|---|---|---|
{fil}

## Veredicto: {ver}

> "Se da la vuelta" exige, por config: Deflated SR>0.95 Y p_perm<0.05 Y PF neto≥1.10
> Y PF IS≥1.0 Y PF OOS≥1.0. La columna **costo/move** mide directamente la tesis:
> si baja muy por debajo de 1 pero el PF sigue <1.1, el problema NUNCA fue el costo —
> es que en NQ no hay señal de dirección, y toca Camino B (mercado menos eficiente).
> Overnight NO es apto para Apex real; válido solo en etapa de recopilación de datos.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
