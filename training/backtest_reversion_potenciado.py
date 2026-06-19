"""
CAMINO A.2 — Test de REVERSIÓN A LA MEDIA propiamente potenciado (efecto de colas).

El test swing (backtest_swing_horizonte.py) dejó un lead: mrev_z multi-día daba PF
neto 1.5–1.76 y OOS-estable, pero NO pasó DSR/permutación porque (a) poca potencia
(~76 trades) y (b) el IC/permutación es el test EQUIVOCADO para un efecto de colas
(solo las desviaciones extremas revierten; el IC sobre todo el rango lo diluye).

Este test ataca eso con la herramienta correcta:
  1. Regla de entrada explícita de COLAS: entrar solo cuando |z| > UMBRAL (sobre-extensión),
     fade (z>+U → SHORT; z<-U → LONG). Una posición a la vez (de-solapa, realista).
     Salida: vuelta a la media (z cruza 0) o stop temporal de H_MAX días.
  2. Significancia por BLOCK-BOOTSTRAP del PnL por trade (respeta autocorrelación),
     NO permutación-sobre-IC. CI de la media + p(media≤0).
  3. Control de ENTRADAS ALEATORIAS: mismo nº de trades, fechas al azar, dirección
     al azar con el MISMO balance long/short → descarta que el edge sea solo la deriva
     alcista del NQ. p-valor de que el rule supera al azar.
  4. Robustez: sensibilidad al umbral × H_MAX, PnL por lado (long/short), por año, OOS.

mrev_z = (close - SMA20)/std20 sobre barras diarias RTH. Neto $3 RT, $2/punto MNQ.
Overnight=sí (válido en recopilación; NO Apex real). Sin dependencias nuevas.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from training.backtest_swing_horizonte import _barras_diarias  # noqa: E402

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/camino-a2-reversion-potenciado-2026-06.md")
COSTO_RT = 3.0
VALOR_PUNTO = 2.0
UMBRALES = [1.5, 2.0, 2.5]  # |z| de entrada
H_MAX = [5, 10, 15]  # stop temporal (días)
N_BOOT = 5000
N_CTRL = 5000
RNG = np.random.default_rng(7)


def _serie_diaria() -> pd.DataFrame:
    import glob

    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    daily = pd.concat([_barras_diarias(c) for c in csvs]).sort_index()
    daily = daily[~daily.index.duplicated(keep="first")]
    c = daily["close"]
    sma, sd = c.rolling(20).mean(), c.rolling(20).std()
    daily["z"] = (c - sma) / sd
    return daily.dropna(subset=["z"])


def _simular(daily: pd.DataFrame, umbral: float, h_max: int):
    """Una posición a la vez. Entrada |z|>umbral (fade). Salida z cruza 0 o h_max días."""
    closes = daily["close"].to_numpy()
    z = daily["z"].to_numpy()
    fechas = daily.index.to_numpy()
    n = len(daily)
    trades = []
    i = 0
    while i < n - 1:
        if abs(z[i]) > umbral:
            direccion = -1 if z[i] > 0 else 1  # fade la extensión
            entrada = closes[i]
            j = i + 1
            while j < n:
                # salida por vuelta a la media (z cruzó 0) o stop temporal
                revirtio = (z[j] <= 0) if direccion == -1 else (z[j] >= 0)
                if revirtio or (j - i) >= h_max:
                    break
                j += 1
            j = min(j, n - 1)
            pnl = (closes[j] - entrada) * direccion * VALOR_PUNTO - COSTO_RT
            trades.append(
                {
                    "entrada_idx": i,
                    "salida_idx": j,
                    "fecha": pd.Timestamp(fechas[i]),
                    "dir": direccion,
                    "dias": j - i,
                    "pnl": pnl,
                }
            )
            i = j + 1  # no solapar
        else:
            i += 1
    return trades


def _pf(pnls):
    g = pnls[pnls > 0].sum()
    p = -pnls[pnls <= 0].sum()
    return float(g / p) if p > 0 else None


def _block_bootstrap_media(pnls, block=5, iters=N_BOOT):
    """CI de la media del PnL/trade vía circular block bootstrap (respeta autocorr)."""
    n = len(pnls)
    if n < 10:
        return None, None, None
    nblocks = int(np.ceil(n / block))
    medias = np.empty(iters)
    for b in range(iters):
        starts = RNG.integers(0, n, size=nblocks)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel() % n
        medias[b] = pnls[idx[:n]].mean()
    lo, hi = np.percentile(medias, [2.5, 97.5])
    p_le0 = float(np.mean(medias <= 0))
    return float(lo), float(hi), p_le0


def _control_aleatorio(daily, n_trades, dias_medio, frac_long, iters=N_CTRL):
    """Null: n_trades entradas al azar, dirección al azar (mismo balance long), holding fijo."""
    closes = daily["close"].to_numpy()
    n = len(closes)
    h = max(1, int(round(dias_medio)))
    medias = np.empty(iters)
    for b in range(iters):
        ent = RNG.integers(0, n - h, size=n_trades)
        dirs = np.where(RNG.random(n_trades) < frac_long, 1, -1)
        pnl = (closes[ent + h] - closes[ent]) * dirs * VALOR_PUNTO - COSTO_RT
        medias[b] = pnl.mean()
    return medias


def _stats(trades, daily, umbral, h_max, run_extra=False):
    pnls = np.array([t["pnl"] for t in trades])
    if len(pnls) < 10:
        return {"umbral": umbral, "h_max": h_max, "n": len(pnls), "insuficiente": True}
    dirs = np.array([t["dir"] for t in trades])
    dias = np.array([t["dias"] for t in trades])
    longs, shorts = pnls[dirs == 1], pnls[dirs == -1]
    pf = _pf(pnls)
    wr = float(np.mean(pnls > 0) * 100)
    sharpe_anual = (
        pnls.mean() / pnls.std(ddof=1) * math.sqrt(len(pnls) / 7.4) if pnls.std(ddof=1) > 0 else 0.0
    )
    # OOS temporal 70/30
    k = int(len(pnls) * 0.70)
    pf_is, pf_oos = _pf(pnls[:k]), _pf(pnls[k:])
    out = {
        "umbral": umbral,
        "h_max": h_max,
        "n": int(len(pnls)),
        "wr": round(wr, 1),
        "pnl_total_$": round(float(pnls.sum()), 0),
        "avg_neto_$": round(float(pnls.mean()), 2),
        "pf_neto": round(pf, 3) if pf else None,
        "sharpe_anual": round(float(sharpe_anual), 3),
        "dias_medio": round(float(dias.mean()), 1),
        "n_long": int((dirs == 1).sum()),
        "pf_long": round(_pf(longs), 3) if len(longs) and _pf(longs) else None,
        "n_short": int((dirs == -1).sum()),
        "pf_short": round(_pf(shorts), 3) if len(shorts) and _pf(shorts) else None,
        "pf_is": round(pf_is, 3) if pf_is else None,
        "pf_oos": round(pf_oos, 3) if pf_oos else None,
    }
    if run_extra:
        lo, hi, p_le0 = _block_bootstrap_media(pnls)
        out["boot_media_ci95"] = [round(lo, 2), round(hi, 2)]
        out["boot_p_media_le0"] = round(p_le0, 4)
        frac_long = (dirs == 1).mean()
        ctrl = _control_aleatorio(daily, len(pnls), dias.mean(), frac_long)
        out["ctrl_media_$"] = round(float(ctrl.mean()), 2)
        out["p_vs_aleatorio"] = round(float(np.mean(ctrl >= pnls.mean())), 4)
        # PF por año
        df = pd.DataFrame(trades)
        df["anio"] = df["fecha"].dt.year
        por_anio = {
            int(a): (round(_pf(g["pnl"].to_numpy()), 2) if _pf(g["pnl"].to_numpy()) else None)
            for a, g in df.groupby("anio")
        }
        out["pf_por_anio"] = por_anio
    return out


def main():
    daily = _serie_diaria()
    print(
        f"Días: {len(daily)} | {daily.index[0].date()} → {daily.index[-1].date()} | "
        f"NETO ${COSTO_RT}/RT | regla: fade |z|>U, salida media o stop temporal\n"
    )

    # barrido de robustez (sin bootstrap pesado)
    print(
        f"{'U':>4}{'Hmax':>6}{'N':>5}{'WR':>7}{'avg$':>8}{'PF':>7}{'PFlong':>8}{'PFshort':>9}{'IS→OOS':>14}"
    )
    print("-" * 70)
    barrido = []
    for u in UMBRALES:
        for h in H_MAX:
            s = _stats(_simular(daily, u, h), daily, u, h)
            barrido.append(s)
            if s.get("insuficiente"):
                print(f"{u:>4}{h:>6}{s['n']:>5}  (insuficiente)")
                continue
            io = f"{s['pf_is']}→{s['pf_oos']}"
            print(
                f"{u:>4}{h:>6}{s['n']:>5}{s['wr']:>6.1f}%{s['avg_neto_$']:>8.1f}"
                f"{s['pf_neto']:>7}{str(s['pf_long']):>8}{str(s['pf_short']):>9}{io:>14}"
            )

    # config principal: la más robusta (mejor PF con OOS estable y n suficiente)
    candidatas = [
        s
        for s in barrido
        if not s.get("insuficiente")
        and s["n"] >= 20
        and s["pf_is"]
        and s["pf_oos"]
        and s["pf_is"] >= 1.0
        and s["pf_oos"] >= 1.0
    ]
    if not candidatas:
        print("\n>>> VEREDICTO: SIN configuración con OOS estable → reversión NO confirmada.")
        _guardar(barrido, None, "SIN configuración con OOS estable — reversión NO confirmada")
        return
    principal = max(candidatas, key=lambda s: s["pf_neto"])
    print(
        f"\n--- Config principal (más robusta): U={principal['umbral']} Hmax={principal['h_max']} "
        f"→ test estadístico completo ---"
    )
    full = _stats(
        _simular(daily, principal["umbral"], principal["h_max"]),
        daily,
        principal["umbral"],
        principal["h_max"],
        run_extra=True,
    )
    print(
        f"  N={full['n']} PF={full['pf_neto']} avg=${full['avg_neto_$']} Sharpe={full['sharpe_anual']}"
    )
    print(
        f"  Long: n={full['n_long']} PF={full['pf_long']} | Short: n={full['n_short']} PF={full['pf_short']}"
    )
    print(
        f"  BLOCK-BOOTSTRAP media/trade CI95={full['boot_media_ci95']} "
        f"p(media≤0)={full['boot_p_media_le0']}"
    )
    print(
        f"  CONTROL aleatorio: media azar=${full['ctrl_media_$']} | "
        f"p(rule≤azar)={full['p_vs_aleatorio']}"
    )
    print(f"  OOS: PF {full['pf_is']}→{full['pf_oos']} | PF por año: {full['pf_por_anio']}")

    # veredicto honesto
    confirmado = (
        full["boot_p_media_le0"] < 0.05
        and full["boot_media_ci95"][0] > 0
        and full["p_vs_aleatorio"] < 0.05
        and full["pf_neto"] >= 1.10
        and full["pf_is"] >= 1.0
        and full["pf_oos"] >= 1.0
        and full["pf_long"]
        and full["pf_short"]
        and full["pf_long"] >= 1.0
        and full["pf_short"] >= 1.0
    )
    if confirmado:
        ver = (
            f"REVERSIÓN CONFIRMADA — U={full['umbral']} Hmax={full['h_max']}: PF {full['pf_neto']}, "
            f"CI95 media>0 ({full['boot_media_ci95']}), supera azar (p={full['p_vs_aleatorio']}), "
            f"OOS estable y ambos lados >1. Edge económico y robusto. Siguiente: sizing + "
            "walk-forward + paper."
        )
    else:
        razones = []
        if full["boot_p_media_le0"] >= 0.05 or full["boot_media_ci95"][0] <= 0:
            razones.append("CI bootstrap de la media incluye 0")
        if full["p_vs_aleatorio"] >= 0.05:
            razones.append(f"no supera entradas aleatorias (p={full['p_vs_aleatorio']})")
        if full["pf_neto"] < 1.10:
            razones.append(f"PF {full['pf_neto']}<1.10")
        if not (
            full["pf_long"]
            and full["pf_short"]
            and full["pf_long"] >= 1.0
            and full["pf_short"] >= 1.0
        ):
            razones.append("un solo lado sostiene el PnL (¿deriva?)")
        ver = "REVERSIÓN NO confirmada — " + "; ".join(razones) + ". No operar; conclusión honesta."
    print(f"\n>>> VEREDICTO: {ver}")
    _guardar(barrido, full, ver)


def _guardar(barrido, full, ver):
    out = BASE / "storage" / "backtest_reversion_potenciado.json"
    out.write_text(
        json.dumps(
            {"barrido": barrido, "principal": full, "veredicto": ver}, indent=2, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")
    if not VAULT_NOTE.parent.exists():
        return
    fil = "\n".join(
        f"| {s['umbral']} | {s['h_max']} | {s['n']} | {s.get('wr', '-')} | {s.get('pf_neto', '-')} | "
        f"{s.get('pf_long', '-')} | {s.get('pf_short', '-')} | {s.get('pf_is', '-')}→{s.get('pf_oos', '-')} |"
        for s in barrido
        if not s.get("insuficiente")
    )
    extra = ""
    if full:
        extra = (
            f"\n## Config principal U={full['umbral']} Hmax={full['h_max']}\n"
            f"- N={full['n']}, PF={full['pf_neto']}, Sharpe={full['sharpe_anual']}\n"
            f"- Block-bootstrap media/trade CI95={full['boot_media_ci95']}, p(media≤0)={full['boot_p_media_le0']}\n"
            f"- Control aleatorio: media azar ${full['ctrl_media_$']}, p(rule≤azar)={full['p_vs_aleatorio']}\n"
            f"- Long PF={full['pf_long']} (n={full['n_long']}) | Short PF={full['pf_short']} (n={full['n_short']})\n"
            f"- OOS PF {full['pf_is']}→{full['pf_oos']} | por año {full['pf_por_anio']}\n"
        )
    VAULT_NOTE.write_text(
        f"""# Camino A.2 — Reversión a la media potenciada (2026-06-17)

> Sigue el lead de [[camino-a-swing-horizonte-2026-06]]. Test de COLAS (no IC): regla
> fade |z|>U, salida a la media o stop temporal, una posición a la vez. Significancia
> por block-bootstrap + control de entradas aleatorias (descarta deriva). Neto ${COSTO_RT}/RT.

| U | Hmax | N | WR% | PF neto | PF long | PF short | PF IS→OOS |
|---|---|---|---|---|---|---|---|
{fil}
{extra}
## Veredicto: {ver}

> "Confirmada" exige: CI95 de la media/trade > 0 (block-bootstrap), p(rule≤azar)<0.05,
> PF≥1.10, OOS IS/OOS≥1.0, y AMBOS lados (long y short)≥1.0 — si solo un lado gana, es
> deriva del NQ, no reversión. Overnight NO apto Apex real.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
