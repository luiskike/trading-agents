"""
Experimento GRATIS: ¿tienen edge las features de VOLUME-DELTA (proxy de order-flow)
y DESVIACIÓN DE VWAP? Sobre los 8 años de barras 1m+volumen que ya tenemos.

Mide, con rigor, si esas features predicen el retorno futuro:
1. Information Coefficient (Spearman) feature vs retorno a 15 min (señal cruda).
2. Cartera por deciles (long top / short bottom en la dirección del IC), NETA de
   costos → Sharpe anualizado, PF.
3. Deflated Sharpe Ratio (corrige por nº de configs probadas) + permutación.

Features (todas de OHLCV, sin comprar nada):
- vwap_z: desviación del precio vs VWAP de sesión, estandarizada (señal de reversión).
- cumdelta_z: delta de volumen acumulado de sesión (presión compra/venta, BVC-proxy),
  estandarizado. delta_barra = vol*(2*close-high-low)/(high-low).

Muestreo NO solapado (cada 15 min) para no inflar la significancia. RTH only.
No usa dependencias nuevas (pandas+numpy+statistics).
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
VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/experimento-volumen-vwap-2026-06.md")
H = 15  # horizonte forward (min)
COSTO_RT = 3.0  # $/round-trip MNQ
VALOR_PUNTO = 2.0
N_TRIALS = 4  # 2 features × 2 direcciones (deflación DSR)
GAMMA = 0.5772156649
Z = NormalDist()
RTH_INI, RTH_FIN = "09:30", "15:45"  # entradas; el forward 15m cae antes del cierre


def _features_dia(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    tp = (d["high"] + d["low"] + d["close"]) / 3
    vol = d["volume"].clip(lower=0)
    cum_v = vol.cumsum().replace(0, np.nan)
    vwap = (tp * vol).cumsum() / cum_v
    dev = d["close"] - vwap
    # z-score expanding dentro del día (mín 30 barras para evitar ruido temprano)
    dev_mean = dev.expanding(30).mean()
    dev_std = dev.expanding(30).std()
    d["vwap_z"] = (dev - dev_mean) / dev_std
    # delta de volumen por barra (BVC-proxy por geometría de vela) y acumulado
    rng = (d["high"] - d["low"]).replace(0, np.nan)
    delta = vol * (2 * d["close"] - d["high"] - d["low"]) / rng
    cum_d = delta.fillna(0).cumsum()
    cd_mean = cum_d.expanding(30).mean()
    cd_std = cum_d.expanding(30).std()
    d["cumdelta_z"] = (cum_d - cd_mean) / cd_std
    # retorno forward (puntos), dentro del día
    d["fwd"] = d["close"].shift(-H) - d["close"]
    # marca de muestreo no solapado: cada H barras desde el inicio del día
    d["keep"] = np.arange(len(d)) % H == 0
    return d


def _cargar_muestras(csv: str) -> pd.DataFrame:
    d = pd.read_csv(csv)
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True).dt.tz_convert("America/New_York")
    d = d.set_index("timestamp").sort_index()
    d = d.between_time(RTH_INI, RTH_FIN)
    out = []
    for _, dia in d.groupby(d.index.date):
        if len(dia) < 60:
            continue
        out.append(_features_dia(dia))
    if not out:
        return pd.DataFrame()
    full = pd.concat(out)
    m = full[
        full["keep"] & full["fwd"].notna() & full["vwap_z"].notna() & full["cumdelta_z"].notna()
    ]
    return m[["vwap_z", "cumdelta_z", "fwd"]]


def _spearman(x, y):
    rx = pd.Series(x).rank().to_numpy()
    ry = pd.Series(y).rank().to_numpy()
    return float(np.corrcoef(rx, ry)[0, 1])


def _dsr(returns: np.ndarray, n_trials: int) -> dict:
    r = returns[~np.isnan(returns)]
    n = len(r)
    m = r.mean()
    s = r.std(ddof=1)
    sr = m / s if s > 0 else 0.0
    skew = float(((r - m) ** 3).mean() / s**3) if s > 0 else 0.0
    kurt = float(((r - m) ** 4).mean() / s**4) if s > 0 else 3.0
    # SR* esperado del máximo de N trials (var de SR entre trials ~ 1/n aprox.)
    var_sr = 1.0 / (n - 1)
    sr_star = math.sqrt(var_sr) * (
        (1 - GAMMA) * Z.inv_cdf(1 - 1.0 / n_trials)
        + GAMMA * Z.inv_cdf(1 - 1.0 / (n_trials * math.e))
    )
    denom = math.sqrt(max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    dsr = Z.cdf((sr - sr_star) * math.sqrt(n - 1) / denom)
    return {"sr_portrade": round(sr, 4), "sr_star": round(sr_star, 4), "dsr": round(float(dsr), 4)}


def _evaluar_feature(nombre, feat, fwd, rng):
    ic = _spearman(feat, fwd)
    direccion = 1 if ic >= 0 else -1  # sigue el signo del IC
    # deciles: long top / short bottom (en la dirección del IC)
    q = pd.qcut(feat, 10, labels=False, duplicates="drop")
    top = fwd[q == q.max()]
    bot = fwd[q == 0]
    # PnL por posición NETO: ret_pts*$2 - costo. Long top, short bottom.
    pnl_top = (top * direccion) * VALOR_PUNTO - COSTO_RT
    pnl_bot = (bot * -direccion) * VALOR_PUNTO - COSTO_RT
    pnl = np.concatenate([np.asarray(pnl_top), np.asarray(pnl_bot)])
    g = pnl[pnl > 0].sum()
    p = -pnl[pnl <= 0].sum()
    pf = float(g / p) if p > 0 else None
    sharpe_anual = (
        pnl.mean() / pnl.std(ddof=1) * math.sqrt(len(pnl) / 8 / 252) if pnl.std(ddof=1) > 0 else 0.0
    )
    dsr = _dsr(pnl, N_TRIALS)
    # permutación: barajar feature vs fwd, ver si |IC| observado es excepcional
    obs = abs(ic)
    perm = np.array([abs(_spearman(rng.permutation(feat), fwd)) for _ in range(2000)])
    p_perm = (np.sum(perm >= obs) + 1) / (2000 + 1)
    return {
        "IC": round(ic, 4),
        "direccion": "rev/mom",
        "n_pos": len(pnl),
        "pf_neto": round(pf, 3) if pf else None,
        "avg_neto": round(float(pnl.mean()), 2),
        "sharpe_anual": round(float(sharpe_anual), 3),
        **dsr,
        "p_permutacion_IC": round(float(p_perm), 4),
    }


def main():
    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    print(f"Cargando {len(csvs)} años (1m, RTH, muestreo cada {H}min)...")
    partes = []
    for csv in csvs:
        m = _cargar_muestras(csv)
        partes.append(m)
        print(f"  {Path(csv).name}: {len(m)} muestras (acum {sum(len(p) for p in partes)})")
    data = pd.concat(partes, ignore_index=True)
    fwd = data["fwd"].to_numpy()
    rng = np.random.default_rng(42)
    print(f"\nTotal muestras no solapadas: {len(data)} | horizonte {H}min | NETO ${COSTO_RT}\n")

    res = {}
    for nombre in ("vwap_z", "cumdelta_z"):
        r = _evaluar_feature(nombre, data[nombre].to_numpy(), fwd, rng)
        res[nombre] = r
        print(f"=== {nombre} ===")
        print(f"  IC (Spearman vs fwd{H}m) = {r['IC']}  | p permutación = {r['p_permutacion_IC']}")
        print(
            f"  Cartera deciles NETA: n={r['n_pos']} PF={r['pf_neto']} "
            f"avg=${r['avg_neto']} Sharpe_anual={r['sharpe_anual']}"
        )
        print(
            f"  Sharpe/trade={r['sr_portrade']} SR*={r['sr_star']} "
            f"DEFLATED SR={r['dsr']} → {'SIGNIFICATIVO' if r['dsr'] > 0.95 else 'NO signif.'}\n"
        )

    # veredicto
    algun_edge = any(r["dsr"] > 0.95 and r["p_permutacion_IC"] < 0.05 for r in res.values())
    ver = (
        "HAY SEÑAL — vale profundizar"
        if algun_edge
        else "SIN edge confiable (features no aportan tras costos+DSR)"
    )
    print(f">>> VEREDICTO: {ver}")

    out = BASE / "storage" / "experimento_volumen_vwap.json"
    out.write_text(
        json.dumps(
            {"muestras": len(data), "horizonte_min": H, "features": res, "veredicto": ver},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    _nota(res, ver, len(data))


def _nota(res, ver, n):
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {k} | {v['IC']} | {v['p_permutacion_IC']} | {v['pf_neto']} | "
        f"{v['sharpe_anual']} | {v['dsr']} |"
        for k, v in res.items()
    )
    VAULT_NOTE.write_text(
        f"""# Experimento volume-delta + VWAP (gratis) — 2026-06-17

> ¿Tienen edge las features de order-flow proxy (volume-delta) y desviación de VWAP,
> sobre los 8 años de 1m+volumen que ya teníamos? Sin comprar nada. Rigor: IC +
> cartera por deciles NETA + Deflated Sharpe + permutación. Ver [[opciones-gratis-2026-06]].

Muestras no solapadas: {n} | horizonte {H} min | neto ${COSTO_RT}/RT.

| Feature | IC (Spearman) | p perm | PF neto | Sharpe anual | Deflated SR |
|---|---|---|---|---|---|
{fil}

## Veredicto: {ver}

> "HAY SEÑAL" exige Deflated SR>0.95 Y p permutación<0.05 en al menos una feature.
> Si NO, las features de volumen/VWAP tampoco aportan edge tras costos — se agota la
> vía gratuita y toca decidir (laboratorio I+D, inversión real, o pausa). Nada de
> esto cambia operaciones en vivo.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
