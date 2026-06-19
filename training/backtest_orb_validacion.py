"""
Validación ROBUSTA del edge ORB por día de semana (jueves) — solo evaluación,
NO cambia ninguna operación en vivo.

Responde: ¿el edge del jueves (PF 1.23/1.43 en el split simple) es real o suerte?
Tres pruebas independientes sobre los trades simulados del ORB estilo ATLAS:

1. BOOTSTRAP — IC 95% de la media de PnL del jueves (¿el IC excluye 0?).
2. PERMUTACIÓN con corrección por comparaciones múltiples — como elegimos el jueves
   DESPUÉS de mirar los 5 días, comparamos su media contra la distribución nula del
   MEJOR de 5 días aleatorios (evita el sesgo de data-snooping). Da un p-valor honesto.
3. WALK-FORWARD anual — PF del jueves (y del lunes, el lastre) año a año: ¿el signo
   se mantiene out-of-sample en la mayoría de los años?

No cambia nada en producción. Guarda storage/backtest_orb_validacion.json y una
nota en el vault. No usa dependencias nuevas (numpy).
"""

import json
import sys
from pathlib import Path

import numpy as np

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from training.backtest_orb_filtros import simular_todos  # noqa: E402

VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/validacion-orb-jueves-2026-06.md")
B = 10000
JUE, LUN = 3, 0


def _pf(pnls: np.ndarray) -> float:
    g = pnls[pnls > 0].sum()
    p = -pnls[pnls < 0].sum()
    return float(g / p) if p > 0 else float("inf")


def main():
    trades = simular_todos()
    rng = np.random.default_rng(42)
    pnl = np.array([t["pnl_usd"] for t in trades])
    wd = np.array([t["weekday"] for t in trades])
    años = np.array([t["fecha"][:4] for t in trades])

    jue = pnl[wd == JUE]
    obs_mean = float(jue.mean())
    obs_pf = _pf(jue)
    print(
        f"\nTotal trades: {len(trades)} | Jueves: {len(jue)} | "
        f"media ${obs_mean:+.2f} | PF {obs_pf:.2f}"
    )

    # 1. Bootstrap IC de la media del jueves
    boot = np.array([rng.choice(jue, size=len(jue), replace=True).mean() for _ in range(B)])
    ci = np.percentile(boot, [2.5, 97.5])
    ci_excluye_0 = ci[0] > 0
    print(
        f"\n[1] Bootstrap media jueves: IC95% = [${ci[0]:+.2f}, ${ci[1]:+.2f}]  "
        f"→ {'EXCLUYE 0 (señal)' if ci_excluye_0 else 'incluye 0 (no concluyente)'}"
    )

    # 2. Permutación corregida por comparaciones múltiples (mejor de 5 días)
    n_jue = int((wd == JUE).sum())
    best_of_5 = np.empty(B)
    for i in range(B):
        perm = rng.permutation(wd)
        best_of_5[i] = max(pnl[perm == d].mean() for d in range(5))
    p_corr = (np.sum(best_of_5 >= obs_mean) + 1) / (B + 1)
    # p simple (sin corregir), como referencia
    simple = np.array([rng.choice(pnl, size=n_jue, replace=False).mean() for _ in range(B)])
    p_simple = (np.sum(simple >= obs_mean) + 1) / (B + 1)
    print(
        f"\n[2] Permutación: p simple = {p_simple:.4f} | "
        f"p CORREGIDO (mejor de 5 días) = {p_corr:.4f}  "
        f"→ {'significativo (<0.05)' if p_corr < 0.05 else 'NO significativo (≥0.05)'}"
    )

    # 3. Walk-forward anual: PF de jueves y lunes por año
    print("\n[3] Walk-forward anual (PF por año):")
    print(f"{'Año':<6}{'Jue N/PF':>16}{'Lun N/PF':>16}")
    print("-" * 38)
    wf = {}
    años_u = sorted(set(años))
    jue_pos = lun_neg = 0
    for y in años_u:
        jy = pnl[(wd == JUE) & (años == y)]
        ly = pnl[(wd == LUN) & (años == y)]
        pj = _pf(jy) if len(jy) else float("nan")
        pl = _pf(ly) if len(ly) else float("nan")
        wf[y] = {
            "jue_n": len(jy),
            "jue_pf": round(pj, 2) if len(jy) else None,
            "lun_n": len(ly),
            "lun_pf": round(pl, 2) if len(ly) else None,
        }
        if len(jy) and pj > 1:
            jue_pos += 1
        if len(ly) and pl < 1:
            lun_neg += 1
        print(f"{y:<6}{f'{len(jy)}/{pj:.2f}':>16}{f'{len(ly)}/{pl:.2f}':>16}")
    print("-" * 38)
    print(
        f"Jueves PF>1 en {jue_pos}/{len(años_u)} años | Lunes PF<1 en {lun_neg}/{len(años_u)} años"
    )

    # Veredicto agregado
    votos = int(sum([bool(ci_excluye_0), bool(p_corr < 0.05), bool(jue_pos >= len(años_u) * 0.7)]))
    veredicto = (
        "ROBUSTO" if votos == 3 else "PARCIAL — vigilar" if votos == 2 else "DÉBIL / probable ruido"
    )
    print(f"\n>>> VEREDICTO jueves: {veredicto} ({votos}/3 pruebas a favor)")

    res = {
        "n_trades": len(trades),
        "jueves_n": len(jue),
        "jueves_media_usd": round(obs_mean, 2),
        "jueves_pf": round(obs_pf, 2),
        "bootstrap_ic95": [round(ci[0], 2), round(ci[1], 2)],
        "ic_excluye_0": bool(ci_excluye_0),
        "p_permutacion_simple": round(p_simple, 4),
        "p_permutacion_corregido": round(p_corr, 4),
        "walk_forward": wf,
        "jueves_pf_pos_años": f"{jue_pos}/{len(años_u)}",
        "lunes_pf_neg_años": f"{lun_neg}/{len(años_u)}",
        "veredicto": veredicto,
        "votos_a_favor": votos,
    }
    out = BASE / "storage" / "backtest_orb_validacion.json"
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nGuardado: {out}")

    _escribir_nota(res)


def _escribir_nota(r: dict):
    if not VAULT_NOTE.parent.exists():
        return
    wf_filas = "\n".join(
        f"| {y} | {v['jue_n']}/{v['jue_pf']} | {v['lun_n']}/{v['lun_pf']} |"
        for y, v in r["walk_forward"].items()
    )
    VAULT_NOTE.write_text(
        f"""# Validación robusta del edge ORB del jueves (2026-06-17)

> Evaluación en segundo plano — **NO cambia ninguna operación en vivo**. Verifica si
> el edge del jueves del backtest ORB es real o suerte, antes de plantear cualquier
> cambio. Ver [[herramientas-y-fuentes-2026-06]] y [[plan-transicion-apex]].

**Datos:** {r["n_trades"]} trades ORB simulados (NQ 1m 2019-2026). Jueves:
{r["jueves_n"]} ops, media ${r["jueves_media_usd"]:+.2f}, PF {r["jueves_pf"]}.

## Resultados de las 3 pruebas
1. **Bootstrap IC95% de la media del jueves:** [${r["bootstrap_ic95"][0]:+.2f},
   ${r["bootstrap_ic95"][1]:+.2f}] → {"EXCLUYE 0 (señal)" if r["ic_excluye_0"] else "incluye 0 (no concluyente)"}.
2. **Permutación (corregida por elegir el mejor de 5 días):** p = {r["p_permutacion_corregido"]}
   → {"significativo" if r["p_permutacion_corregido"] < 0.05 else "NO significativo"} (p simple {r["p_permutacion_simple"]}).
3. **Walk-forward anual:** jueves PF>1 en {r["jueves_pf_pos_años"]} años;
   lunes PF<1 en {r["lunes_pf_neg_años"]} años.

| Año | Jue N/PF | Lun N/PF |
|-----|----------|----------|
{wf_filas}

## Veredicto
**{r["veredicto"]}** ({r["votos_a_favor"]}/3 pruebas a favor).

> Interpretación: 3/3 = edge real, plantear filtro gated; 2/3 = prometedor pero
> vigilar con más datos; ≤1/3 = probable ruido, NO actuar. En todos los casos, el
> edge global del ORB sigue siendo delgado (PF ~1.09) — esto es refinamiento, no
> el arreglo del edge primario.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
