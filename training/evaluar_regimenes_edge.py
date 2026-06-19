"""
Reevaluación del edge en los regímenes que sobrevivieron costos:
SOBREEXTENDIDO y TENDENCIA_BAJISTA_FUERTE.

⚠️ Sesgo de selección: estos 2 se eligieron POR tener el PF más alto in-sample.
Por eso aquí se exige: neto de costos + split out-of-sample + bootstrap del IC de la
media + desglose por dirección, para distinguir edge real de cherry-picking.
Usa los 2,216 trades del backtest extendido (no re-corre). Ver
[[validacion-estado-proyecto-2026-06]].
"""

import json
import sys
from pathlib import Path

import numpy as np

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
RESULTS = BASE / "storage" / "backtest_results_extendido_2019_2026.json"
VAULT_NOTE = Path("C:/ATLAS-Knowledge/RAW/articulos/edge-regimenes-supervivientes-2026-06.md")
COSTO_RT = 3.0
OBJETIVO = ["SOBREEXTENDIDO", "TENDENCIA_BAJISTA_FUERTE"]
B = 10000


def _m(net: np.ndarray) -> dict:
    n = len(net)
    if n == 0:
        return {"n": 0, "wr": None, "pf": None, "avg": None, "pnl": 0.0}
    g = net[net > 0].sum()
    p = -net[net <= 0].sum()
    return {
        "n": n,
        "wr": round((net > 0).mean() * 100, 1),
        "pf": round(g / p, 3) if p > 0 else None,
        "avg": round(net.mean(), 2),
        "pnl": round(net.sum(), 0),
    }


def main():
    trades = json.loads(RESULTS.read_text())["trades"]
    rng = np.random.default_rng(42)
    print(f"Trades totales: {len(trades)} | costo ${COSTO_RT} round-trip | NETO\n")

    res = {}
    grupos = OBJETIVO + ["COMBINADO"]
    for g in grupos:
        if g == "COMBINADO":
            sel = [t for t in trades if t["regimen"] in OBJETIVO]
        else:
            sel = [t for t in trades if t["regimen"] == g]
        net = np.array([float(t["pnl_usd"]) - COSTO_RT for t in sel])
        years = np.array([int(t["anio"]) for t in sel])
        dirs = np.array([t["direccion"] for t in sel])
        m = _m(net)

        # OOS split
        tr = _m(net[years < 2024])
        te = _m(net[years >= 2024])
        # bootstrap IC de la media
        if len(net) >= 10:
            boot = np.array([rng.choice(net, len(net), replace=True).mean() for _ in range(B)])
            ci = [
                round(float(np.percentile(boot, 2.5)), 2),
                round(float(np.percentile(boot, 97.5)), 2),
            ]
        else:
            ci = None
        # por dirección
        by_dir = {d: _m(net[dirs == d]) for d in ("BUY", "SELL")}
        # por año (PF)
        py = {int(y): _m(net[years == y])["pf"] for y in sorted(set(years.tolist()))}

        res[g] = {
            "global": m,
            "oos_train": tr,
            "oos_test": te,
            "ic95_media": ci,
            "por_direccion": by_dir,
            "pf_por_anio": py,
        }

        print(f"=== {g} ===")
        print(
            f"  Global: n={m['n']} WR={m['wr']}% PF={m['pf']} avg=${m['avg']} PnL=${m['pnl']:+,.0f}"
        )
        print(
            f"  OOS train(19-23): n={tr['n']} PF={tr['pf']}  |  "
            f"test(24-26): n={te['n']} PF={te['pf']}"
        )
        print(
            f"  IC95% media neta: {ci}  "
            f"({'EXCLUYE 0' if ci and ci[0] > 0 else 'incluye 0' if ci else 'n<10'})"
        )
        print(
            f"  Por dirección: BUY n={by_dir['BUY']['n']} PF={by_dir['BUY']['pf']} | "
            f"SELL n={by_dir['SELL']['n']} PF={by_dir['SELL']['pf']}"
        )
        print(f"  PF por año: {py}")
        # veredicto
        oos_ok = (tr["pf"] or 0) > 1 and (te["pf"] or 0) > 1
        ci_ok = bool(ci and ci[0] > 0)
        n_ok = m["n"] >= 200
        votos = sum([oos_ok, ci_ok, n_ok])
        ver = (
            "EDGE PLAUSIBLE"
            if votos == 3
            else "PROMETEDOR pero frágil"
            if votos == 2
            else "NO confiable (sesgo/ruido/n bajo)"
        )
        py = {k: (float(v) if v is not None else None) for k, v in py.items()}
        res[g]["pf_por_anio"] = py
        res[g]["veredicto"] = ver
        res[g]["votos"] = int(votos)
        print(f"  >>> {ver} ({votos}/3: OOS={oos_ok}, IC excluye0={ci_ok}, n>=200={n_ok})\n")

    out = BASE / "storage" / "edge_regimenes.json"
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Guardado: {out}")
    _nota(res)


def _nota(res: dict):
    if not VAULT_NOTE.parent.exists():
        return
    secciones = []
    for g, r in res.items():
        m = r["global"]
        tr = r["oos_train"]
        te = r["oos_test"]
        bd = r["por_direccion"]
        secciones.append(f"""### {g} — {r["veredicto"]} ({r["votos"]}/3)
- Global (neto): n={m["n"]}, WR {m["wr"]}%, **PF {m["pf"]}**, avg ${m["avg"]}, PnL ${m["pnl"]:+,.0f}
- OOS: train 19-23 PF {tr["pf"]} (n={tr["n"]}) | test 24-26 PF {te["pf"]} (n={te["n"]})
- IC95% media neta: {r["ic95_media"]} ({"EXCLUYE 0 → señal" if r["ic95_media"] and r["ic95_media"][0] > 0 else "incluye 0 → no concluyente"})
- Por dirección: BUY PF {bd["BUY"]["pf"]} (n={bd["BUY"]["n"]}) | SELL PF {bd["SELL"]["pf"]} (n={bd["SELL"]["n"]})
- PF por año: {r["pf_por_anio"]}""")
    VAULT_NOTE.write_text(
        f"""# Reevaluación del edge en regímenes supervivientes (2026-06-17)

> Enfoque en SOBREEXTENDIDO y TENDENCIA_BAJISTA_FUERTE (los que sobrevivieron costos
> en [[pf-real-con-costos-2026-06]]). **Todo NETO de costos (${COSTO_RT} round-trip).**
> ⚠️ Sesgo de selección: se eligieron por su PF in-sample alto; por eso se exige OOS
> + bootstrap + n. Ver [[validacion-estado-proyecto-2026-06]].

{chr(10).join(secciones)}

## Lectura honesta
- Veredicto por grupo arriba. "EDGE PLAUSIBLE" exige las 3: OOS>1 en ambos periodos,
  IC de la media que excluya 0, y n≥200.
- **TENDENCIA_BAJISTA_FUERTE** tiene muestra muy chica (~52) → aunque el PF luzca
  alto, es estadísticamente frágil (IC ancho); tratar con escepticismo.
- Si algún grupo da "EDGE PLAUSIBLE", el siguiente paso NO es operarlo aún, sino:
  (1) confirmar con permutación/Deflated Sharpe, (2) ver si la lógica tiene sentido
  (¿mean-reversion en SOBREEXTENDIDO? ¿short en tendencia bajista?), (3) validar en
  vivo/sombra. Seguimos en recopilación; no se cambian operaciones.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
