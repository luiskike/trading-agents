"""Fase C — "Valida mi idea": pasa un setup repetible del alumno por las compuertas
honestas del harness y devuelve un SÍ/NO limpio.

Filosofía (ver docs/rumbo.md): el alumno nota un patrón mientras opera NQ ("los
jueves la ruptura aguanta", "solo funciona a favor de la dirección interna del
rango", "necesito rango ancho")... y en lugar de creérselo por intuición, lo
**expresa como una regla** y el harness le responde con rigor: ¿eso es un edge real
o es selección por azar?

Valida ideas expresadas como FILTROS sobre un setup con generador de candidatos y
8 años de datos (Databento 1m). Setups disponibles (`--setup`):
  - orb  — ruptura del rango de apertura (backtest_orb_filtros).
  - vwap — retroceso al VWAP de sesión (backtest_vwap_pullback).
La idea = un filtro de contexto sobre los candidatos del setup. El harness
pregunta: ese filtro, ¿añade edge sobre el setup base, o no?

Tres compuertas (mismo espíritu que backtest_orb_validacion.py), todas NETAS de costos:
  1. BOOTSTRAP — IC95% de la media neta del subconjunto: ¿excluye 0?
  2. PERMUTACIÓN — ¿la media del subconjunto supera a subconjuntos aleatorios del
     MISMO tamaño sacados de TODOS los candidatos? (p-valor honesto: prueba si el
     filtro selecciona algo especial o equivale a elegir trades al azar).
  3. WALK-FORWARD — train (≤2023) / test (≥2024): ¿PF>1 NETO en AMBOS periodos?
Más una compuerta de PODER: sin muestra suficiente el veredicto es INSUFICIENTE
(honesto: no se decide con pocos trades).

No cambia NADA en vivo. Sin dependencias nuevas (numpy + la infra ORB existente).
Espejo opcional en el vault y storage/validar_idea_*.json.
"""

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from training.backtest_orb_filtros import (  # noqa: E402
    COSTO_RT,
    DIAS,
    metricas,
    simular_todos,
)

B_DEFAULT = 10000
N_MIN = 30  # poder mínimo total para emitir veredicto
N_MIN_TEST = 12  # poder mínimo en el periodo test del walk-forward
CORTE_WF = "2024"  # train < CORTE_WF <= test
VAULT_DIR = Path("C:/ATLAS-Knowledge/Profesor")

DIAS_MAP = {"lun": 0, "mar": 1, "mie": 2, "mié": 2, "jue": 3, "vie": 4}

# Setups con generador de candidatos. Cada uno define cómo se llama su pool, su
# medida de magnitud (sobre la que filtran rango_min/max) y qué significa `aligned`.
SETUPS = {
    "orb": {
        "etiqueta": "ORB — ruptura del rango de apertura",
        "corto": "ORB base",
        "magnitud": "rango ORB",
        "alineado": "la dirección interna del rango",
    },
    "vwap": {
        "etiqueta": "Retroceso a VWAP",
        "corto": "VWAP base",
        "magnitud": "extensión previa a VWAP",
        "alineado": "la pendiente del VWAP",
    },
    "momentum": {
        "etiqueta": "Momentum intradía (1ª → última media hora)",
        "corto": "MOM base",
        "magnitud": "movimiento de la 1ª media hora",
        "alineado": "la dirección de la sesión",
    },
}


@dataclass
class IdeaSpec:
    """Una idea del alumno expresada como filtro sobre los candidatos de un setup.

    Campos None = "no filtra por esto". `dias` es un conjunto de weekdays 0-4.
    `alineado`: True = solo entradas a favor (orb: dirección interna del rango;
    vwap: pendiente del VWAP); False = solo en contra; None = ambas.
    `rango_min`/`rango_max` filtran la magnitud del setup (orb: rango en pts;
    vwap: extensión previa al retroceso en pts).
    """

    nombre: str
    lado: str | None = None  # "BUY" | "SELL" | None (ambos)
    dias: tuple[int, ...] | None = None  # weekdays 0-4
    alineado: bool | None = None
    rango_min: float | None = None
    rango_max: float | None = None
    vol_rel_min: float | None = None  # participación: vol 1a hora vs 20 sesiones previas
    cruces_max: int | None = None  # régimen VWAP (Lee 2025): cruces del VWAP hasta la entrada
    setup: str = "orb"

    def descripcion(self) -> str:
        cfg = SETUPS[self.setup]
        partes = []
        if self.lado:
            partes.append("solo " + ("largos" if self.lado == "BUY" else "cortos"))
        if self.dias is not None:
            partes.append("días " + "/".join(DIAS[d] for d in sorted(self.dias)))
        if self.alineado is True:
            partes.append(f"a favor de {cfg['alineado']}")
        elif self.alineado is False:
            partes.append(f"en contra de {cfg['alineado']}")
        if self.rango_min is not None:
            partes.append(f"{cfg['magnitud']} ≥ {self.rango_min:g} pts")
        if self.rango_max is not None:
            partes.append(f"{cfg['magnitud']} ≤ {self.rango_max:g} pts")
        if self.vol_rel_min is not None:
            partes.append(f"vol. relativo 1a hora ≥ {self.vol_rel_min:g}×")
        if self.cruces_max is not None:
            partes.append(f"día tendencial (cruces VWAP ≤ {self.cruces_max})")
        return "; ".join(partes) if partes else f"sin filtros (= {cfg['corto']})"


def parsear_idea(
    nombre: str,
    lado: str | None = None,
    dias: str | None = None,
    alineado: bool | None = None,
    rango_min: float | None = None,
    rango_max: float | None = None,
    vol_rel_min: float | None = None,
    cruces_max: int | None = None,
    setup: str = "orb",
) -> IdeaSpec:
    """Construye un IdeaSpec desde argumentos de CLI (dias = 'jue,vie')."""
    if setup not in SETUPS:
        raise ValueError(f"setup debe ser uno de {sorted(SETUPS)}, no {setup!r}")
    lado_n = lado.upper() if lado else None
    if lado_n not in (None, "BUY", "SELL"):
        raise ValueError(f"lado debe ser BUY o SELL, no {lado!r}")
    dias_t: tuple[int, ...] | None = None
    if dias:
        try:
            dias_t = tuple(DIAS_MAP[d.strip().lower()] for d in dias.split(",") if d.strip())
        except KeyError as e:
            raise ValueError(f"día no reconocido {e}; usa lun,mar,mie,jue,vie") from None
    return IdeaSpec(
        nombre=nombre,
        lado=lado_n,
        dias=dias_t,
        alineado=alineado,
        rango_min=rango_min,
        rango_max=rango_max,
        vol_rel_min=vol_rel_min,
        cruces_max=cruces_max,
        setup=setup,
    )


def _magnitud(t: dict) -> float:
    """Magnitud del candidato: `magnitud` (setups nuevos) u `orb_range` (ORB)."""
    return t.get("magnitud", t.get("orb_range", 0.0))


def aplicar_filtro(trades: list[dict], spec: IdeaSpec) -> list[dict]:
    """Aplica el filtro del alumno a los candidatos del setup (función pura)."""
    out = trades
    if spec.lado:
        out = [t for t in out if t["side"] == spec.lado]
    if spec.dias is not None:
        out = [t for t in out if t["weekday"] in spec.dias]
    if spec.alineado is not None:
        out = [t for t in out if bool(t["aligned"]) == spec.alineado]
    if spec.rango_min is not None:
        out = [t for t in out if _magnitud(t) >= spec.rango_min]
    if spec.rango_max is not None:
        out = [t for t in out if _magnitud(t) <= spec.rango_max]
    if spec.vol_rel_min is not None:
        # días sin dato de participación (arranque de la ventana) quedan fuera
        out = [t for t in out if t.get("vol_rel") is not None and t["vol_rel"] >= spec.vol_rel_min]
    if spec.cruces_max is not None:
        out = [
            t
            for t in out
            if t.get("cruces_vwap") is not None and t["cruces_vwap"] <= spec.cruces_max
        ]
    return out


def _neto(t: dict) -> float:
    return t["pnl_usd"] - COSTO_RT


def gate_bootstrap(netos: list[float], B: int, rng: np.random.Generator) -> dict:
    """IC95% de la media neta por bootstrap. ¿Excluye 0?"""
    arr = np.asarray(netos, dtype=float)
    boot = np.array([rng.choice(arr, size=len(arr), replace=True).mean() for _ in range(B)])
    ci = np.percentile(boot, [2.5, 97.5])
    return {
        "media": round(float(arr.mean()), 2),
        "ic95": [round(float(ci[0]), 2), round(float(ci[1]), 2)],
        "excluye_0": bool(ci[0] > 0),
    }


def gate_permutacion(
    netos_all: list[float], k: int, obs_mean: float, B: int, rng: np.random.Generator
) -> dict:
    """¿La media del subconjunto del alumno supera a subconjuntos aleatorios del mismo
    tamaño k sacados de TODOS los candidatos? p = P(azar >= observado)."""
    arr = np.asarray(netos_all, dtype=float)
    sims = np.array([rng.choice(arr, size=k, replace=False).mean() for _ in range(B)])
    p = (np.sum(sims >= obs_mean) + 1) / (B + 1)
    return {"p": round(float(p), 4), "significativo": bool(p < 0.05)}


def gate_walkforward(trades: list[dict], corte: str = CORTE_WF) -> dict:
    """PF NETO en train (<corte) y test (>=corte). Pasa solo si PF>1 en AMBOS y el
    test tiene muestra suficiente."""
    train = [t for t in trades if t["fecha"][:4] < corte]
    test = [t for t in trades if t["fecha"][:4] >= corte]
    mtr, mte = metricas(train), metricas(test)
    pf_tr = mtr["pf"] if mtr["pf"] is not None else 0.0
    pf_te = mte["pf"] if mte["pf"] is not None else 0.0
    ambos = pf_tr > 1 and pf_te > 1 and mte["n"] >= N_MIN_TEST
    return {"train": mtr, "test": mte, "ambos_pf_mayor_1": bool(ambos)}


@dataclass
class Resultado:
    spec: IdeaSpec
    n: int
    base: dict
    sub: dict
    poder_ok: bool
    bootstrap: dict | None = None
    permutacion: dict | None = None
    walk_forward: dict | None = None
    votos: int = 0
    veredicto: str = ""
    avisos: list[str] = field(default_factory=list)


def validar(
    spec: IdeaSpec,
    trades: list[dict] | None = None,
    B: int = B_DEFAULT,
    seed: int = 42,
) -> Resultado:
    """Pasa la idea por las tres compuertas y devuelve un veredicto honesto."""
    if trades is None:
        trades = cargar_candidatos(spec.setup)
    rng = np.random.default_rng(seed)

    sub = aplicar_filtro(trades, spec)
    base_m = metricas(trades)
    sub_m = metricas(sub)
    n = len(sub)
    poder_ok = n >= N_MIN

    res = Resultado(spec=spec, n=n, base=base_m, sub=sub_m, poder_ok=poder_ok)

    if not poder_ok:
        res.veredicto = "INSUFICIENTE — muestra muy pequeña"
        res.avisos.append(
            f"Solo {n} trades cumplen tu filtro (mínimo {N_MIN}). Sin muestra no se decide: "
            "afloja el filtro o junta más datos."
        )
        return res

    netos_sub = [_neto(t) for t in sub]
    netos_all = [_neto(t) for t in trades]

    res.bootstrap = gate_bootstrap(netos_sub, B, rng)
    res.permutacion = gate_permutacion(netos_all, n, res.bootstrap["media"], B, rng)
    res.walk_forward = gate_walkforward(sub)

    votos = int(
        res.bootstrap["excluye_0"]
        + res.permutacion["significativo"]
        + res.walk_forward["ambos_pf_mayor_1"]
    )
    res.votos = votos
    if votos == 3:
        res.veredicto = "SÍ — edge limpio (las 3 compuertas)"
    elif votos == 2:
        res.veredicto = "PROMETEDOR — vigilar con más muestra (2/3)"
    else:
        res.veredicto = "NO — probable azar (≤1/3)"

    # Honestidad: el setup base es delgado; un filtro que no supera al base no añade edge.
    base_pf = base_m["pf"] or 0.0
    sub_pf = sub_m["pf"] or 0.0
    if votos >= 2 and sub_pf <= base_pf + 0.03:
        res.avisos.append(
            f"Tu PF ({sub_pf:.2f}) no supera de forma clara al "
            f"{SETUPS[spec.setup]['corto']} ({base_pf:.2f}): "
            "el filtro casi no añade edge sobre operar todo."
        )
    res.avisos.append(
        "Aviso de data-snooping: si probaste muchas ideas y te quedas con la que pasa, "
        "el p-valor está inflado. Vale para UNA idea pre-declarada, no para barrer filtros."
    )
    return res


# Cache por setup (simular 8 años es caro; se reutiliza entre ideas).
_CACHE_TRADES: dict[str, list[dict]] = {}


def cargar_candidatos(setup: str = "orb", verbose: bool = False) -> list[dict]:
    if setup not in SETUPS:
        raise ValueError(f"setup debe ser uno de {sorted(SETUPS)}, no {setup!r}")
    if setup not in _CACHE_TRADES:
        if setup == "vwap":
            from training.backtest_vwap_pullback import simular_todos_vwap

            _CACHE_TRADES[setup] = simular_todos_vwap(verbose=verbose)
        elif setup == "momentum":
            from training.backtest_intraday_momentum import simular_todos_momentum

            _CACHE_TRADES[setup] = simular_todos_momentum(verbose=verbose)
        else:
            _CACHE_TRADES[setup] = simular_todos(verbose=verbose)
    return _CACHE_TRADES[setup]


def _fmt_m(m: dict) -> str:
    wr = f"{m['wr']:.1f}%" if m["wr"] is not None else "-"
    pf = f"{m['pf']:.2f}" if m["pf"] is not None else "-"
    return f"N={m['n']}  WR={wr}  PnL=${m['pnl']:+,.0f}  Avg=${m['avg']:+.1f}  PF={pf}"


def render(res: Resultado) -> str:
    s = res.spec
    cfg = SETUPS[s.setup]
    L = [
        f"🔬 VALIDA MI IDEA — harness honesto ({cfg['etiqueta']}, NQ, neto de costos)",
        "",
        f"Idea: «{s.nombre}»",
        f"Filtro: {s.descripcion()}",
        "",
        f"  {cfg['corto']:<10} {_fmt_m(res.base)}",
        f"  Tu idea:   {_fmt_m(res.sub)}",
    ]
    if not res.poder_ok:
        L += ["", f">>> VEREDICTO: {res.veredicto}"]
        L += ["", *(f"⚠️ {a}" for a in res.avisos)]
        return "\n".join(L)

    b, p, wf = res.bootstrap, res.permutacion, res.walk_forward
    pf_tr = wf["train"]["pf"]
    pf_te = wf["test"]["pf"]
    L += [
        "",
        "Compuertas:",
        f"  [{'✅' if b['excluye_0'] else '❌'}] Bootstrap media neta: "
        f"IC95% [${b['ic95'][0]:+.2f}, ${b['ic95'][1]:+.2f}] "
        f"→ {'excluye 0' if b['excluye_0'] else 'incluye 0'}",
        f"  [{'✅' if p['significativo'] else '❌'}] Permutación vs azar: "
        f"p={p['p']:.4f} → {'significativo' if p['significativo'] else 'NO significativo'}",
        f"  [{'✅' if wf['ambos_pf_mayor_1'] else '❌'}] Walk-forward: "
        f"train PF={pf_tr if pf_tr is not None else '-'} (N={wf['train']['n']}) / "
        f"test PF={pf_te if pf_te is not None else '-'} (N={wf['test']['n']}) "
        f"→ {'PF>1 en ambos' if wf['ambos_pf_mayor_1'] else 'no se sostiene'}",
        "",
        f">>> VEREDICTO: {res.veredicto}  ({res.votos}/3 compuertas)",
        "",
        *(f"⚠️ {a}" for a in res.avisos),
    ]
    return "\n".join(L)


def _to_dict(res: Resultado) -> dict:
    s = res.spec
    return {
        "idea": s.nombre,
        "setup": s.setup,
        "filtro": {
            "lado": s.lado,
            "dias": list(s.dias) if s.dias is not None else None,
            "alineado": s.alineado,
            "rango_min": s.rango_min,
            "rango_max": s.rango_max,
            "vol_rel_min": s.vol_rel_min,
            "cruces_max": s.cruces_max,
            "descripcion": s.descripcion(),
        },
        "n": res.n,
        "setup_base": res.base,
        "subconjunto": res.sub,
        "poder_ok": res.poder_ok,
        "bootstrap": res.bootstrap,
        "permutacion": res.permutacion,
        "walk_forward": res.walk_forward,
        "votos": res.votos,
        "veredicto": res.veredicto,
        "avisos": res.avisos,
    }


def _slug(nombre: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in nombre.lower())
    return "-".join(p for p in keep.split("-") if p)[:48] or "idea"


def guardar(res: Resultado) -> Path:
    """Guarda el JSON en storage/ y un espejo humano en el vault (si existe)."""
    slug = f"{res.spec.setup}-{_slug(res.spec.nombre)}"
    out = BASE / "storage" / f"validar_idea_{slug}.json"
    out.write_text(json.dumps(_to_dict(res), indent=2, ensure_ascii=False), encoding="utf-8")
    if VAULT_DIR.exists():
        nota = VAULT_DIR / f"valida-idea-{slug}.md"
        nota.write_text(
            "# Valida mi idea — " + res.spec.nombre + "\n\n"
            "> Resultado del harness honesto (Fase C). NO cambia nada en vivo.\n"
            "> Ver [[reportes-semanales]] y [[curriculo]].\n\n```\n" + render(res) + "\n```\n",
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
        description="Valida una idea de trading (filtro sobre un setup) por las "
        "compuertas honestas."
    )
    ap.add_argument("nombre", help='nombre de tu idea, ej: "ruptura solo jueves"')
    ap.add_argument(
        "--setup",
        choices=sorted(SETUPS),
        default="orb",
        help="pool de candidatos: orb (ruptura apertura) o vwap (retroceso a VWAP)",
    )
    ap.add_argument("--lado", choices=["BUY", "SELL"], help="solo largos o solo cortos")
    ap.add_argument("--dias", help="días de semana, ej: jue,vie")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--alineado", action="store_true", help="solo a favor (rango/pendiente VWAP)")
    g.add_argument("--contra", action="store_true", help="solo en contra (rango/pendiente VWAP)")
    ap.add_argument("--rango-min", type=float, help="magnitud mínima en pts (rango/extensión)")
    ap.add_argument("--rango-max", type=float, help="magnitud máxima en pts (rango/extensión)")
    ap.add_argument(
        "--vol-rel-min",
        type=float,
        help="participación mínima: vol. 1a hora vs media 20 sesiones (solo setup orb)",
    )
    ap.add_argument(
        "--cruces-max",
        type=int,
        help="día tendencial: máx. cruces del VWAP hasta la entrada (solo setup vwap)",
    )
    ap.add_argument("--no-guardar", action="store_true", help="no escribir json/vault")
    args = ap.parse_args()

    alineado = True if args.alineado else (False if args.contra else None)
    spec = parsear_idea(
        args.nombre,
        lado=args.lado,
        dias=args.dias,
        alineado=alineado,
        rango_min=args.rango_min,
        rango_max=args.rango_max,
        vol_rel_min=args.vol_rel_min,
        cruces_max=args.cruces_max,
        setup=args.setup,
    )
    res = validar(spec)
    print(render(res))
    if not args.no_guardar:
        out = guardar(res)
        print(f"\nGuardado: {out}")


if __name__ == "__main__":
    main()
