"""Fase D — Pairs por cointegración sobre universo ETF pre-declarado (paso #6).

Lección del intento de junio (camino B.2, BTC-ETH, NO confirmado): el fallo no
fue la regla sino el PAR — su spread no revierte (half-life 356 días). Los
surveys de stat-arb (U. Varsovia 19/2025 y 22/2025) coinciden: la selección del
par manda sobre los umbrales. Este experimento añade exactamente eso: un
protocolo de selección sobre un universo pre-declarado, con la selección hecha
SOLO en train y el veredicto salido SOLO del test.

TODO PRE-DECLARADO (vault: material-de-estudio-2026-07, antes de descargar datos):
  - Universo (lógica económica, fijado a ciegas): GLD-SLV, EWA-EWC, XLE-USO,
    GDX-GLD, QQQ-SPY (control esperado-negativo), XLF-KBE, KO-PEP, XOM-CVX.
  - Datos: yfinance diario ajustado 2012-01-01 → hoy (cache en storage/).
  - Split: train 2012-2021 (selección) / test 2022-hoy (veredicto).
  - Selección en train: λ<0 con half-life ∈ [5,60]d en el train completo Y
    ∈ [5,90]d en cada mitad (estabilidad). Sin test de más pares si fallan.
  - Regla ÚNICA sin barrido: W=60, z_in=2.0, z_out=0.5, h_max=20, una posición
    a la vez por par; costo 0.05% por pata (0.10% el par, dos patas).
  - Veredicto en test (por par y portafolio agregado): estándar "confirmado" de
    junio — block-boot CI95>0 y p(media≤0)<0.05, supera entradas aleatorias
    (p<0.05), PF≥1.10, DSR>0.95 con n_trials=8 (la multiplicidad ES el universo),
    n≥20 trades en test.

Anti-lookahead idéntico a junio: β/μ/σ del spread con ventana rodante que
excluye t. Market-neutral: si algo pasa, no puede ser deriva. Sin deps nuevas.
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

UNIVERSO = [
    ("GLD", "SLV"),
    ("EWA", "EWC"),
    ("XLE", "USO"),
    ("GDX", "GLD"),
    ("QQQ", "SPY"),  # control: spread tecnológico con tendencia secular — debería NO pasar
    ("XLF", "KBE"),
    ("KO", "PEP"),
    ("XOM", "CVX"),
]
DATA_START = "2012-01-01"
TRAIN_FIN = "2021-12-31"  # selección ≤ aquí; test = desde 2022
W = 60
Z_IN = 2.0
Z_OUT = 0.5
H_MAX = 20
COST_LEG_RT = 0.0005  # 0.05% por pata (ETF/acción líquida, conservador)
COST_PAIR = 2 * COST_LEG_RT
HL_TRAIN = (5.0, 60.0)  # half-life admisible en train completo
HL_MITADES = (5.0, 90.0)  # y en cada mitad del train (estabilidad)
N_MIN_TEST = 20
N_TRIALS = len(UNIVERSO)
N_BOOT = 5000
N_CTRL = 5000
RNG = np.random.default_rng(7)

CACHE_CSV = BASE / "storage" / "pairs_etf_daily.csv"


def cargar_precios() -> pd.DataFrame:
    """Cierres diarios ajustados del universo (cache local para reproducibilidad)."""
    if CACHE_CSV.exists():
        return pd.read_csv(CACHE_CSV, index_col=0, parse_dates=True)
    import yfinance as yf

    tickers = sorted({t for par in UNIVERSO for t in par})
    data = yf.download(tickers, start=DATA_START, auto_adjust=True, progress=False)["Close"]
    data = data.dropna(how="all")
    data.to_csv(CACHE_CSV)
    return data


def half_life(sp: np.ndarray) -> tuple[float, float]:
    """(λ, half-life en días) del spread por AR(1): Δsp = c + λ·sp_lag."""
    dsp = np.diff(sp)
    lam = float(np.polyfit(sp[:-1], dsp, 1)[0])
    if -2 < lam < 0:
        hl = -math.log(2) / math.log(1 + lam)
    else:
        hl = float("inf")
    return lam, float(hl)


def _spread_train(la: np.ndarray, lb: np.ndarray) -> np.ndarray:
    b, a = np.polyfit(lb, la, 1)
    return la - (b * lb + a)


def seleccionar(la: np.ndarray, lb: np.ndarray) -> dict:
    """Protocolo de selección PRE-declarado, solo con datos de train."""
    sp = _spread_train(la, lb)
    lam, hl = half_life(sp)
    mitad = len(sp) // 2
    _, hl1 = half_life(sp[:mitad])
    _, hl2 = half_life(sp[mitad:])
    pasa = (
        lam < 0
        and HL_TRAIN[0] <= hl <= HL_TRAIN[1]
        and HL_MITADES[0] <= hl1 <= HL_MITADES[1]
        and HL_MITADES[0] <= hl2 <= HL_MITADES[1]
    )
    return {
        "lambda": round(lam, 5),
        "half_life": round(hl, 1) if math.isfinite(hl) else None,
        "hl_mitad1": round(hl1, 1) if math.isfinite(hl1) else None,
        "hl_mitad2": round(hl2, 1) if math.isfinite(hl2) else None,
        "pasa": bool(pasa),
    }


def signals(la: np.ndarray, lb: np.ndarray, w: int = W):
    """z-score y β rodantes, SOLO con pasado (excluye t). Igual que junio."""
    n = len(la)
    z = np.full(n, np.nan)
    beta = np.full(n, np.nan)
    for t in range(w, n):
        x = lb[t - w : t]
        y = la[t - w : t]
        b, a = np.polyfit(x, y, 1)
        sp_past = y - (b * x + a)
        mu, sd = sp_past.mean(), sp_past.std(ddof=1)
        if sd > 0:
            sp_t = la[t] - (b * lb[t] + a)
            z[t] = (sp_t - mu) / sd
            beta[t] = b
    return z, beta


def simular_par(la, lb, fechas, z, beta) -> list[dict]:
    """Fade del spread con la regla única pre-declarada. PnL log, neto de 2 patas."""
    n = len(la)
    trades = []
    i = W
    while i < n - 1:
        if not np.isnan(z[i]) and abs(z[i]) > Z_IN:
            direccion = -1 if z[i] > 0 else 1
            be, la_e, lb_e = beta[i], la[i], lb[i]
            j = i + 1
            while j < n:
                if np.isnan(z[j]):
                    j += 1
                    continue
                if abs(z[j]) < Z_OUT or (j - i) >= H_MAX:
                    break
                j += 1
            j = min(j, n - 1)
            pnl_spread = (la[j] - la_e) - be * (lb[j] - lb_e)
            trades.append(
                {
                    "fecha": pd.Timestamp(fechas[i]),
                    "dias": int(j - i),
                    "ret": float(direccion * pnl_spread - COST_PAIR),
                }
            )
            i = j + 1
        else:
            i += 1
    return trades


def _pf(p: np.ndarray):
    g = p[p > 0].sum()
    q = -p[p <= 0].sum()
    return round(float(g / q), 3) if q > 0 else None


def _block_boot(rets: np.ndarray, block: int = 5, iters: int = N_BOOT):
    n = len(rets)
    nb = int(np.ceil(n / block))
    medias = np.empty(iters)
    for b in range(iters):
        st = RNG.integers(0, n, size=nb)
        idx = (st[:, None] + np.arange(block)[None, :]).ravel() % n
        medias[b] = rets[idx[:n]].mean()
    return float(np.percentile(medias, 2.5)), float(np.mean(medias <= 0))


def _control_aleatorio(la, lb, z, beta, idx_test, n_trades, h, iters: int = N_CTRL):
    """Null: entrar en días AL AZAR del test (misma regla de fade y holding fijo)."""
    validos = idx_test[~np.isnan(z[idx_test])]
    validos = validos[validos < len(la) - 1]
    medias = np.empty(iters)
    for b in range(iters):
        ent = RNG.choice(validos, size=n_trades, replace=True)
        sal = np.minimum(ent + h, len(la) - 1)
        direccion = np.where(z[ent] > 0, -1, 1)
        pnl = (la[sal] - la[ent]) - beta[ent] * (lb[sal] - lb[ent])
        medias[b] = (direccion * pnl - COST_PAIR).mean()
    return medias


def evaluar_test(nombre, la, lb, fechas, test_desde) -> dict:
    z, beta = signals(la, lb)
    trades = simular_par(la, lb, fechas, z, beta)
    tr_test = [t for t in trades if t["fecha"] >= test_desde]
    out = {"par": nombre, "n_train": len(trades) - len(tr_test), "n_test": len(tr_test)}
    if len(tr_test) < N_MIN_TEST:
        out["veredicto"] = f"INSUFICIENTE — {len(tr_test)} trades en test (mínimo {N_MIN_TEST})"
        return out
    rets = np.array([t["ret"] for t in tr_test])
    dias = np.array([t["dias"] for t in tr_test])
    n_years = max(1.0, (pd.Timestamp(fechas[-1]) - pd.Timestamp(test_desde)).days / 365.25)
    tpa = len(rets) / n_years
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(tpa) if rets.std(ddof=1) > 0 else 0.0
    lo, p_le0 = _block_boot(rets)
    idx_test = np.where(fechas >= test_desde)[0]
    ctrl = _control_aleatorio(la, lb, z, beta, idx_test, len(rets), max(1, int(round(dias.mean()))))
    out.update(
        {
            "wr": round(float(np.mean(rets > 0) * 100), 1),
            "avg_pct": round(float(rets.mean()) * 100, 3),
            "pf": _pf(rets),
            "sharpe_anual": round(float(sharpe), 3),
            "dias_medio": round(float(dias.mean()), 1),
            "boot_ci95_lo_pct": round(lo * 100, 4),
            "boot_p_media_le0": round(p_le0, 4),
            "ctrl_media_pct": round(float(ctrl.mean()) * 100, 4),
            "p_vs_aleatorio": round(float(np.mean(ctrl >= rets.mean())), 4),
            **_dsr(rets, N_TRIALS),
        }
    )
    confirmado = (
        lo > 0
        and p_le0 < 0.05
        and out["p_vs_aleatorio"] < 0.05
        and (out["pf"] or 0) >= 1.10
        and out["dsr"] > 0.95
    )
    out["veredicto"] = "CONFIRMADO" if confirmado else "NO confirmado"
    return out


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    px = cargar_precios()
    test_desde = pd.Timestamp(TRAIN_FIN) + pd.Timedelta(days=1)
    print(
        f"Universo: {len(UNIVERSO)} pares | datos {px.index[0].date()} → {px.index[-1].date()} "
        f"| train ≤ {TRAIN_FIN} | test desde {test_desde.date()}"
    )
    print(f"Regla única: W={W} z_in={Z_IN} z_out={Z_OUT} h_max={H_MAX} costo par {COST_PAIR:.2%}\n")

    seleccion = {}
    print(f"{'Par':<10}{'λ':>10}{'HL':>8}{'HL_m1':>8}{'HL_m2':>8}  selección (solo train)")
    print("-" * 62)
    for a, b in UNIVERSO:
        nombre = f"{a}-{b}"
        sub = px[[a, b]].dropna()
        train = sub.loc[: pd.Timestamp(TRAIN_FIN)]
        if len(train) < 500:
            seleccion[nombre] = {"pasa": False, "razon": "datos insuficientes en train"}
            print(f"{nombre:<10}  (datos insuficientes)")
            continue
        s = seleccionar(np.log(train[a].to_numpy()), np.log(train[b].to_numpy()))
        seleccion[nombre] = s
        print(
            f"{nombre:<10}{s['lambda']:>10}{str(s['half_life']):>8}{str(s['hl_mitad1']):>8}"
            f"{str(s['hl_mitad2']):>8}  {'✅ PASA' if s['pasa'] else '❌ no pasa'}"
        )

    elegidos = [par for par in UNIVERSO if seleccion[f"{par[0]}-{par[1]}"].get("pasa")]
    resultados = []
    if not elegidos:
        print("\nNingún par pasó la selección en train — no hay nada que operar en test.")
    for a, b in elegidos:
        nombre = f"{a}-{b}"
        sub = px[[a, b]].dropna()
        r = evaluar_test(
            nombre,
            np.log(sub[a].to_numpy()),
            np.log(sub[b].to_numpy()),
            sub.index.to_numpy(),
            np.datetime64(test_desde),
        )
        resultados.append(r)
        print(f"\n--- TEST {nombre} (2022→hoy) ---")
        if "pf" not in r:
            print(f"  {r['veredicto']}")
            continue
        print(
            f"  N={r['n_test']} WR={r['wr']}% avg={r['avg_pct']}% PF={r['pf']} "
            f"Sharpe={r['sharpe_anual']} DSR={r['dsr']}"
        )
        print(
            f"  boot CI95_lo={r['boot_ci95_lo_pct']}% p(≤0)={r['boot_p_media_le0']} | "
            f"azar media={r['ctrl_media_pct']}% p(rule≤azar)={r['p_vs_aleatorio']}"
        )
        print(f"  >>> {r['veredicto']}")

    # Portafolio agregado (todos los trades test de los pares elegidos)
    confirmados = [r for r in resultados if r.get("veredicto") == "CONFIRMADO"]
    veredicto = (
        f"{len(confirmados)} par(es) CONFIRMADO(s) de {len(elegidos)} seleccionados "
        f"(universo {len(UNIVERSO)})"
        if confirmados
        else f"NO confirmado — {len(elegidos)} par(es) seleccionados en train, ninguno pasa "
        "el estándar en test. Conclusión honesta."
    )
    print(f"\n>>> VEREDICTO GLOBAL: {veredicto}")

    out = BASE / "storage" / "pairs_etf_faseD.json"
    out.write_text(
        json.dumps(
            {
                "universo": [f"{a}-{b}" for a, b in UNIVERSO],
                "regla": {
                    "W": W,
                    "z_in": Z_IN,
                    "z_out": Z_OUT,
                    "h_max": H_MAX,
                    "costo_par": COST_PAIR,
                },
                "split": {"train_fin": TRAIN_FIN, "test_desde": str(test_desde.date())},
                "seleccion_train": seleccion,
                "resultados_test": resultados,
                "veredicto": veredicto,
            },
            indent=2,
            ensure_ascii=False,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")


if __name__ == "__main__":
    main()
