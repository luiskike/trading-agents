"""Minar ideas del motor — el puente descubridor → harness (rumbo fusionado).

El descubridor de patrones (`tools/descubridor_patrones.py`) extrae reglas
candidatas de las señales contrafactuales del motor, pero mueren en "pendiente
de revisión humana". Este módulo las hace **presentar examen**: cada regla pasa
por las mismas compuertas honestas que una corazonada humana en `validar_idea`.

Rigor incorporado:
  - Las compuertas se evalúan SOLO sobre el 20% temporal fuera-de-muestra que el
    árbol nunca vio (el mismo corte 80/20 del descubridor). Nada de estadística
    sobre datos de entrenamiento.
  - Minar = barrer k reglas → los p-valores se corrigen por **Bonferroni**
    (p < 0.05/k). Sin corrección, el barrido infla los hallazgos.
  - Neto de costos (COSTO_RT del harness, convertido a puntos).
  - ANTI-REGLAS (señales a EVITAR) se validan en espejo: ¿el subconjunto pierde
    de forma significativa? Un "sí" ahí también es conocimiento accionable (filtro).
  - Compuerta de poder: n<30 en OOS → INSUFICIENTE (no se decide con poco).

Límite honesto: el outcome es `ret_30m` (movimiento a 30 min en la dirección del
candidato), NO un trade completo con stop/target. Una regla validada aquí dice
"selecciona señales cuyo movimiento supera costos" — condición necesaria, no
suficiente: antes de operarla necesita backtest como setup completo.

CLI: `python -m training.minar_ideas [--b N] [--no-guardar]`
También corre semanal desde el motor (job `minar_ideas`, domingos).
"""

import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from tools.descubridor_patrones import (  # noqa: E402
    _cargar_dataset,
    _condicion_legible,
    entrenar_y_extraer,
)
from training.backtest_orb_filtros import COSTO_RT, VALOR_PUNTO  # noqa: E402
from training.validar_idea import (  # noqa: E402
    N_MIN,
    N_MIN_TEST,
    gate_bootstrap,
    gate_permutacion,
)

B_DEFAULT = 5000
ALPHA = 0.05
COSTO_PTS = COSTO_RT / VALOR_PUNTO  # mismo costo del harness, en puntos
VAULT_DIR = Path("C:/ATLAS-Knowledge/Patrones")


@dataclass
class ReglaValidada:
    condiciones: list
    tipo: str  # "REGLA" | "ANTI-REGLA"
    n: int
    media_neta: float | None = None
    poder_ok: bool = False
    bootstrap: dict | None = None
    permutacion: dict | None = None
    walk_forward: dict | None = None
    votos: int = 0
    veredicto: str = ""

    def descripcion(self) -> str:
        return " Y ".join(_condicion_legible(f, o, t) for f, o, t in self.condiciones)


@dataclass
class ResultadoMineria:
    n_dataset: int
    n_oos: int
    k_reglas: int
    alpha_corregido: float | None = None
    reglas: list = field(default_factory=list)
    estado: str = "ok"  # ok | insuficiente | sin_reglas
    avisos: list = field(default_factory=list)


def _mascara(X_oos, condiciones) -> np.ndarray:
    """Aplica las condiciones de una regla al bloque OOS (misma lógica que la
    validación holdout del descubridor)."""
    mask = np.ones(len(X_oos), dtype=bool)
    for feat, op, thr in condiciones:
        col = X_oos[feat].values
        mask &= (col <= thr) if op == "<=" else (col > thr)
    return mask


def _gate_walkforward_pts(netos: np.ndarray) -> dict:
    """Media neta > 0 en las DOS mitades temporales del OOS (con muestra mínima
    en la segunda). Equivalente en puntos al walk-forward del harness."""
    mitad = len(netos) // 2
    a, b = netos[:mitad], netos[mitad:]
    media_a = float(a.mean()) if len(a) else 0.0
    media_b = float(b.mean()) if len(b) else 0.0
    ambos = bool(media_a > 0 and media_b > 0 and len(b) >= N_MIN_TEST)
    return {
        "oos1": {"n": int(len(a)), "media": round(media_a, 2)},
        "oos2": {"n": int(len(b)), "media": round(media_b, 2)},
        "ambos_positivos": ambos,
    }


def validar_reglas(df=None, B: int = B_DEFAULT, seed: int = 42) -> ResultadoMineria:
    """Extrae las reglas del descubridor y las pasa por las 3 compuertas sobre
    el 20% fuera-de-muestra, con corrección Bonferroni por barrido."""
    if df is None:
        df = _cargar_dataset()
    if df is None or len(df) < 500:
        n = 0 if df is None else len(df)
        return ResultadoMineria(
            n_dataset=n,
            n_oos=0,
            k_reglas=0,
            estado="insuficiente",
            avisos=[f"Solo {n} señales etiquetadas (mínimo 500)."],
        )

    reglas_raw, X, _y, corte = entrenar_y_extraer(df)
    ret_oos = df["ret_30m"].to_numpy(dtype=float)[corte:]
    X_oos = X.iloc[corte:]
    res = ResultadoMineria(n_dataset=len(df), n_oos=len(ret_oos), k_reglas=len(reglas_raw))
    if not reglas_raw:
        res.estado = "sin_reglas"
        res.avisos.append("El descubridor no extrajo reglas con soporte suficiente.")
        return res

    # Bonferroni: se prueban k reglas → cada una debe pasar un umbral más duro.
    res.alpha_corregido = ALPHA / len(reglas_raw)
    rng = np.random.default_rng(seed)

    for r in reglas_raw:
        # Signo: REGLA apuesta a que el subconjunto GANA; ANTI-REGLA a que PIERDE.
        signo = 1.0 if r["tipo"] == "REGLA" else -1.0
        netos_all = signo * (ret_oos - COSTO_PTS)
        mask = _mascara(X_oos, r["condiciones"])
        netos_sub = netos_all[mask]

        rv = ReglaValidada(condiciones=r["condiciones"], tipo=r["tipo"], n=int(mask.sum()))
        rv.poder_ok = rv.n >= N_MIN
        if not rv.poder_ok:
            rv.veredicto = "INSUFICIENTE — poca muestra fuera-de-muestra"
            res.reglas.append(rv)
            continue

        rv.media_neta = round(float(netos_sub.mean()), 2)
        rv.bootstrap = gate_bootstrap(list(netos_sub), B, rng)
        rv.permutacion = gate_permutacion(list(netos_all), rv.n, rv.bootstrap["media"], B, rng)
        # La significancia se decide con el alpha CORREGIDO, no el 0.05 crudo.
        rv.permutacion["significativo"] = bool(rv.permutacion["p"] < res.alpha_corregido)
        rv.walk_forward = _gate_walkforward_pts(netos_sub)

        rv.votos = int(
            rv.bootstrap["excluye_0"]
            + rv.permutacion["significativo"]
            + rv.walk_forward["ambos_positivos"]
        )
        if rv.votos == 3:
            rv.veredicto = "SÍ — pasa el harness (3/3)"
        elif rv.votos == 2:
            rv.veredicto = "PROMETEDOR — vigilar con más muestra (2/3)"
        else:
            rv.veredicto = "NO — probable azar (≤1/3)"
        res.reglas.append(rv)

    res.avisos.append(
        f"p-valores corregidos por Bonferroni (k={res.k_reglas} reglas → "
        f"significativo si p<{res.alpha_corregido:.4f})."
    )
    res.avisos.append(
        "Outcome = ret_30m neto (movimiento a 30 min), NO un trade completo: una regla "
        "que pasa necesita backtest como setup con stop/salida antes de operarse."
    )
    return res


def render(res: ResultadoMineria) -> str:
    L = [
        "⛏️ IDEAS DEL MOTOR — reglas del descubridor pasadas por el harness",
        "",
        f"Dataset: {res.n_dataset} señales contrafactuales etiquetadas | "
        f"validación sobre {res.n_oos} fuera-de-muestra (20% temporal)",
    ]
    if res.estado != "ok":
        L += ["", f">>> {res.estado.upper()}", *(f"⚠️ {a}" for a in res.avisos)]
        return "\n".join(L)

    L.append(f"Reglas evaluadas: {res.k_reglas}")
    for i, rv in enumerate(res.reglas, 1):
        L += ["", f"— {rv.tipo} {i}: SI {rv.descripcion()}", f"  N(oos)={rv.n}"]
        if not rv.poder_ok:
            L.append(f"  >>> {rv.veredicto}")
            continue
        b, p, wf = rv.bootstrap, rv.permutacion, rv.walk_forward
        objetivo = "gana" if rv.tipo == "REGLA" else "pierde (evitarla suma)"
        L += [
            f"  Apuesta: el subconjunto {objetivo} | media neta {rv.media_neta:+.2f} pts",
            f"  [{'✅' if b['excluye_0'] else '❌'}] Bootstrap IC95% "
            f"[{b['ic95'][0]:+.2f}, {b['ic95'][1]:+.2f}] pts",
            f"  [{'✅' if p['significativo'] else '❌'}] Permutación p={p['p']:.4f} "
            f"(umbral corregido {res.alpha_corregido:.4f})",
            f"  [{'✅' if wf['ambos_positivos'] else '❌'}] Walk-forward OOS: "
            f"{wf['oos1']['media']:+.2f} (N={wf['oos1']['n']}) / "
            f"{wf['oos2']['media']:+.2f} (N={wf['oos2']['n']})",
            f"  >>> {rv.veredicto}  ({rv.votos}/3)",
        ]
    L += ["", *(f"⚠️ {a}" for a in res.avisos)]
    return "\n".join(L)


def _to_dict(res: ResultadoMineria) -> dict:
    return {
        "ts_utc": datetime.now(UTC).isoformat(),
        "n_dataset": res.n_dataset,
        "n_oos": res.n_oos,
        "k_reglas": res.k_reglas,
        "alpha_corregido": res.alpha_corregido,
        "estado": res.estado,
        "avisos": res.avisos,
        "reglas": [
            {
                "tipo": rv.tipo,
                "condiciones": [list(c) for c in rv.condiciones],
                "descripcion": rv.descripcion(),
                "n_oos": rv.n,
                "media_neta_pts": rv.media_neta,
                "poder_ok": rv.poder_ok,
                "bootstrap": rv.bootstrap,
                "permutacion": rv.permutacion,
                "walk_forward": rv.walk_forward,
                "votos": rv.votos,
                "veredicto": rv.veredicto,
            }
            for rv in res.reglas
        ],
    }


def guardar(res: ResultadoMineria) -> Path:
    """JSON en storage/ + espejo humano en el vault (junto a los patrones)."""
    out = BASE / "storage" / "minar_ideas.json"
    out.write_text(json.dumps(_to_dict(res), indent=2, ensure_ascii=False), encoding="utf-8")
    if VAULT_DIR.exists():
        nota = VAULT_DIR / "patrones-harness.md"
        nota.write_text(
            "# Patrones del motor — examen del harness\n\n"
            "> Las reglas de [[patrones-descubiertos]] ya no mueren en 'pendiente de\n"
            "> revisión': cada una presenta examen ante las 3 compuertas del harness\n"
            "> sobre el 20% fuera-de-muestra, con corrección Bonferroni por barrido.\n"
            "> Se regenera semanal (job `minar_ideas`).\n\n"
            "```\n" + render(res) + "\n```\n",
            encoding="utf-8",
        )
    return out


def main():
    import argparse

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description="Pasa las reglas del descubridor de patrones por el harness honesto."
    )
    ap.add_argument("--b", type=int, default=B_DEFAULT, help="iteraciones bootstrap/permutación")
    ap.add_argument("--no-guardar", action="store_true", help="no escribir json/vault")
    args = ap.parse_args()

    res = validar_reglas(B=args.b)
    print(render(res))
    if not args.no_guardar:
        print(f"\nGuardado: {guardar(res)}")


if __name__ == "__main__":
    main()
