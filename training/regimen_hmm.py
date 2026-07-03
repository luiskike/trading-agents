"""Paso #7 de la cola de material: HMM de 2 estados como filtro de riesgo.

Referencia práctica: QuantStart / QuantifiedStrategies — el uso clásico del HMM
en trading es de FILTRO: detectar el estado de volatilidad y no operar (o reducir)
en el estado hostil. Aquí se examina esa idea con el estándar del harness.

TODO PRE-DECLARADO (vault: material-de-estudio-2026-07, antes de correr):
  - HMM gaussiano de 2 estados sobre retornos log DIARIOS RTH del NQ
    (close 15:55 ET, Databento 2019-2026). Implementación propia en numpy
    (Baum-Welch con escalado; sin dependencias nuevas), seed fija.
  - Ajuste SOLO en train (fechas ≤ 2023-12-31). Estados etiquetados por σ:
    "baja_vol" = menor sigma.
  - Asignación CAUSAL: estado del día t = argmax de P(s_t | r_1..r_{t-1})
    (predicción alpha_{t-1}·A con parámetros congelados). El retorno del propio
    día NUNCA se usa para clasificarlo.
  - Afirmación ÚNICA: los candidatos ORB en días "baja_vol" superan al pool ORB
    completo → gates estándar (bootstrap IC95, permutación de subconjuntos del
    mismo tamaño, walk-forward ≤2023/≥2024 — OOS también para el HMM). n_trials=1.
  - La pata "HMM vs régimen heurístico del motor" queda POSPUESTA por poder
    (~100 trades en vivo); aquí solo un descriptivo si hay datos.
"""

import glob
import json
import sys
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from training.backtest_orb_filtros import _cargar_1m_et, metricas, simular_todos  # noqa: E402
from training.validar_idea import (  # noqa: E402
    gate_bootstrap,
    gate_permutacion,
    gate_walkforward,
)

TRAIN_FIN = "2023-12-31"
K = 2
MAX_ITER = 200
TOL = 1e-6
SEED = 42
RTH_CLOSE = time(15, 55)


# ── HMM gaussiano de 2 estados (numpy puro) ──────────────────────────────────


def _pdf(r: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    """Matriz (n,K) de densidades normales."""
    z = (r[:, None] - mu[None, :]) / sd[None, :]
    return np.exp(-0.5 * z * z) / (sd[None, :] * np.sqrt(2 * np.pi))


def entrenar_hmm(r: np.ndarray, seed: int = SEED) -> dict:
    """Baum-Welch con escalado para K=2 estados gaussianos. Devuelve parámetros."""
    rng = np.random.default_rng(seed)
    sd0 = float(np.std(r))
    mu = np.array([0.0, 0.0])
    sd = np.array([0.5 * sd0, 2.0 * sd0])
    A = np.array([[0.95, 0.05], [0.05, 0.95]])
    pi = np.array([0.5, 0.5])
    n = len(r)
    loglik_prev = -np.inf
    for _ in range(MAX_ITER):
        B = np.maximum(_pdf(r, mu, sd), 1e-300)
        alpha = np.zeros((n, K))
        c = np.zeros(n)
        alpha[0] = pi * B[0]
        c[0] = alpha[0].sum()
        alpha[0] /= c[0]
        for t in range(1, n):
            alpha[t] = (alpha[t - 1] @ A) * B[t]
            c[t] = alpha[t].sum()
            alpha[t] /= c[t]
        beta = np.zeros((n, K))
        beta[-1] = 1.0
        for t in range(n - 2, -1, -1):
            beta[t] = (A @ (B[t + 1] * beta[t + 1])) / c[t + 1]
        gamma = alpha * beta
        gamma /= np.maximum(gamma.sum(axis=1, keepdims=True), 1e-300)
        xi_num = np.zeros((K, K))
        for t in range(n - 1):
            xi_t = (alpha[t][:, None] * A) * (B[t + 1] * beta[t + 1])[None, :] / c[t + 1]
            xi_num += xi_t
        A = xi_num / np.maximum(xi_num.sum(axis=1, keepdims=True), 1e-300)
        pi = gamma[0]
        w = gamma.sum(axis=0)
        mu = (gamma * r[:, None]).sum(axis=0) / np.maximum(w, 1e-300)
        var = (gamma * (r[:, None] - mu[None, :]) ** 2).sum(axis=0) / np.maximum(w, 1e-300)
        sd = np.sqrt(np.maximum(var, 1e-12))
        loglik = float(np.log(c).sum())
        if abs(loglik - loglik_prev) < TOL:
            break
        loglik_prev = loglik
    _ = rng  # seed reservada para inicializaciones futuras; el init actual es determinista
    return {"mu": mu, "sd": sd, "A": A, "pi": pi, "loglik": loglik}


def estados_causales(r: np.ndarray, params: dict) -> np.ndarray:
    """Estado PREDICHO por día: s_t = argmax P(s_t | r_1..r_{t-1}), parámetros
    congelados. El retorno del día t no participa en su propia clasificación."""
    mu, sd, A, pi = params["mu"], params["sd"], params["A"], params["pi"]
    n = len(r)
    B = np.maximum(_pdf(r, mu, sd), 1e-300)
    pred = np.zeros(n, dtype=int)
    pred[0] = int(np.argmax(pi))
    alpha = pi * B[0]
    alpha /= alpha.sum()
    for t in range(1, n):
        pred[t] = int(np.argmax(alpha @ A))
        alpha = (alpha @ A) * B[t]
        alpha /= alpha.sum()
    return pred


# ── Datos diarios y examen ───────────────────────────────────────────────────


def cierres_diarios() -> pd.Series:
    """Serie de cierres RTH (última vela ≤ 15:55 ET) por sesión, 8 años."""
    cierres = {}
    for csv in sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv"))):
        df = _cargar_1m_et(csv)
        for fecha, dia in df.groupby(df.index.date):
            if pd.Timestamp(fecha).weekday() >= 5:
                continue
            rth = dia.between_time(time(9, 30), RTH_CLOSE)
            if len(rth) >= 200:
                cierres[pd.Timestamp(fecha)] = float(rth["close"].iloc[-1])
    return pd.Series(cierres).sort_index()


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    px = cierres_diarios()
    r = np.log(px / px.shift(1)).dropna()
    fechas = r.index
    print(f"Retornos diarios RTH: {len(r)} sesiones {fechas[0].date()} → {fechas[-1].date()}")

    mask_train = fechas <= pd.Timestamp(TRAIN_FIN)
    params = entrenar_hmm(r[mask_train].to_numpy())
    low = int(np.argmin(params["sd"]))
    print(
        f"HMM train ≤{TRAIN_FIN}: σ_baja={params['sd'][low] * 100:.2f}%/d "
        f"σ_alta={params['sd'][1 - low] * 100:.2f}%/d | "
        f"persistencia A[baja,baja]={params['A'][low, low]:.3f} "
        f"A[alta,alta]={params['A'][1 - low, 1 - low]:.3f}"
    )

    pred = estados_causales(r.to_numpy(), params)
    estado_por_fecha = {
        f.strftime("%Y-%m-%d"): ("baja_vol" if s == low else "alta_vol")
        for f, s in zip(fechas, pred, strict=True)
    }
    n_baja = sum(1 for v in estado_por_fecha.values() if v == "baja_vol")
    print(f"Días clasificados (causal): {n_baja} baja_vol / {len(pred) - n_baja} alta_vol")

    # ── Examen pre-declarado: ORB solo en días de baja volatilidad ──────────
    trades = simular_todos(verbose=False)
    sub = [t for t in trades if estado_por_fecha.get(t["fecha"]) == "baja_vol"]
    base_m, sub_m = metricas(trades), metricas(sub)
    print(f"\nORB base:      N={base_m['n']} WR={base_m['wr']}% PF={base_m['pf']}")
    print(f"ORB baja_vol:  N={sub_m['n']} WR={sub_m['wr']}% PF={sub_m['pf']}")

    from training.backtest_orb_filtros import COSTO_RT

    rng = np.random.default_rng(SEED)
    netos_sub = [t["pnl_usd"] - COSTO_RT for t in sub]
    netos_all = [t["pnl_usd"] - COSTO_RT for t in trades]
    boot = gate_bootstrap(netos_sub, B=10000, rng=rng)
    perm = gate_permutacion(netos_all, len(sub), boot["media"], B=10000, rng=rng)
    wf = gate_walkforward(sub)
    votos = int(boot["excluye_0"] + perm["significativo"] + wf["ambos_pf_mayor_1"])
    veredicto = (
        "SÍ — el filtro HMM añade edge (3/3)"
        if votos == 3
        else ("PROMETEDOR (2/3)" if votos == 2 else "NO — probable azar (≤1/3)")
    )
    print("\nCompuertas (afirmación pre-declarada, n_trials=1):")
    print(
        f"  [{'✅' if boot['excluye_0'] else '❌'}] Bootstrap IC95% "
        f"[${boot['ic95'][0]:+.2f}, ${boot['ic95'][1]:+.2f}]"
    )
    print(f"  [{'✅' if perm['significativo'] else '❌'}] Permutación p={perm['p']:.4f}")
    print(
        f"  [{'✅' if wf['ambos_pf_mayor_1'] else '❌'}] Walk-forward: "
        f"train PF={wf['train']['pf']} (N={wf['train']['n']}) / "
        f"test PF={wf['test']['pf']} (N={wf['test']['n']})"
    )
    pf_base = base_m["pf"] or 0.0
    pf_sub = sub_m["pf"] or 0.0
    if votos >= 2 and pf_sub <= pf_base + 0.03:
        print(f"  ⚠️ PF filtrado ({pf_sub}) no supera claro al base ({pf_base}).")
    print(f"\n>>> VEREDICTO: {veredicto}  ({votos}/3)")

    out = BASE / "storage" / "regimen_hmm.json"
    out.write_text(
        json.dumps(
            {
                "hmm": {
                    "sigma_baja_pct": round(params["sd"][low] * 100, 3),
                    "sigma_alta_pct": round(params["sd"][1 - low] * 100, 3),
                    "mu_pct": [round(m * 100, 4) for m in params["mu"].tolist()],
                    "A": np.round(params["A"], 4).tolist(),
                    "train_fin": TRAIN_FIN,
                },
                "dias": {"baja_vol": n_baja, "alta_vol": int(len(pred) - n_baja)},
                "orb_base": base_m,
                "orb_baja_vol": sub_m,
                "compuertas": {"bootstrap": boot, "permutacion": perm, "walk_forward": wf},
                "votos": votos,
                "veredicto": veredicto,
                "definicion": "HMM 2 estados gaussiano (numpy, Baum-Welch, seed 42) sobre "
                "log-ret diarios RTH; fit <=2023; estado causal argmax P(s_t|r_1..t-1); "
                "afirmacion: ORB en dias baja_vol > pool ORB; neto de costos",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Guardado: {out}")


if __name__ == "__main__":
    main()
