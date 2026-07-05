"""Descubridor de patrones — extrae reglas legibles de los datos etiquetados.

Entrena un árbol de decisión sobre las señales contrafactuales etiquetadas
(senales_contrafactuales: contexto al momento de la señal + precio 15/30/60
min después) y extrae las hojas con win rate alto/bajo como REGLAS CANDIDATAS
legibles, validadas contra un holdout temporal (último 20%).

Las reglas se escriben en el vault Obsidian (Patrones/patrones-descubiertos.md)
como propuestas — NO se activan solas: el humano decide cuáles convertir en
estrategia/filtro. Diseñado para correr a diario sin coste: si no hay datos
suficientes (MIN_MUESTRAS), sale en silencio.
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

logger = logging.getLogger("ATLAS")

MIN_MUESTRAS = 500  # mínimo de señales etiquetadas para intentar entrenar
UMBRAL_WIN_PTS = 5.0  # pts a 30 min para considerar "win" (cubre ruido/spread)
MIN_SOPORTE_HOJA = 30  # muestras mínimas por hoja del árbol
WIN_RATE_REGLA = 0.60  # hoja con win rate >= esto → regla candidata
WIN_RATE_ANTIREGLA = 0.35  # hoja con win rate <= esto → anti-regla (evitar)

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"


def _vault_path() -> Path | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        if cfg.get("obsidian", {}).get("activo", False):
            return Path(cfg["obsidian"]["vault_path"])
    except Exception:
        pass
    return None


def _cargar_dataset():
    """DataFrame de señales contrafactuales etiquetadas con features y label."""
    import pandas as pd

    from data.db import connect

    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, candidato, senal_final, bloqueado_por, "
            "confianza, umbral, precio, contexto_json, precio_30m "
            "FROM senales_contrafactuales "
            "WHERE etiquetado=1 AND precio_30m IS NOT NULL "
            "ORDER BY timestamp"
        ).fetchall()
    if not rows:
        return None

    datos = []
    for ts, cand, _senal_final, bloq, conf, umbral, precio, ctx_json, p30 in rows:
        try:
            ctx = json.loads(ctx_json) if ctx_json else {}
        except Exception:
            ctx = {}
        desglose = ctx.get("desglose_confianza") or {}
        ret = (p30 - precio) if cand == "BUY" else (precio - p30)
        datos.append(
            {
                "candidato": cand,
                "bloqueado_por": bloq or "ninguno",
                "confianza": float(conf or 0),
                "umbral": float(umbral or 0),
                "consenso": int(ctx.get("consenso") or 0),
                "regimen": ctx.get("regimen") or "DESCONOCIDO",
                "momento_sesion": ctx.get("momento_sesion") or "?",
                "tendencia_1m": ctx.get("tendencia_1m") or "NEUTRAL",
                "tendencia_15m": ctx.get("tendencia_15m") or "NEUTRAL",
                "tendencia_1h": ctx.get("tendencia_1h") or "NEUTRAL",
                "tendencia_fuerza": float(ctx.get("tendencia_fuerza") or 0),
                "volumen_relativo": float(ctx.get("volumen_relativo") or 1.0),
                "presion_bajista": int(ctx.get("presion_bajista") or 0),
                "f1": float(desglose.get("f1_tecnico") or 0),
                "f2": float(desglose.get("f2_prediccion") or 0),
                "f3": float(desglose.get("f3_consenso") or 0),
                "f4": float(desglose.get("f4_regimen") or 0),
                "f5": float(desglose.get("f5_sesion") or 0),
                "hora_utc": int(str(ts)[11:13] or 0),
                "ret_30m": ret,
                "win": int(ret > UMBRAL_WIN_PTS),
            }
        )
    return pd.DataFrame(datos)


_CATEGORICAS = [
    "candidato",
    "bloqueado_por",
    "regimen",
    "momento_sesion",
    "tendencia_1m",
    "tendencia_15m",
    "tendencia_1h",
]


def _extraer_reglas(arbol, feature_names, X_hold, y_hold):
    """Recorre las hojas del árbol y devuelve reglas legibles con validación
    en holdout. Cada regla: condiciones, soporte train, win rate train,
    soporte holdout, win rate holdout."""
    import numpy as np

    tree = arbol.tree_
    reglas = []

    def _recorrer(nodo, condiciones):
        if tree.children_left[nodo] == -1:  # hoja
            n = int(tree.n_node_samples[nodo])
            valores = tree.value[nodo][0]
            win_rate = float(valores[1] / valores.sum()) if valores.sum() else 0.0
            if n < MIN_SOPORTE_HOJA:
                return
            if not (win_rate >= WIN_RATE_REGLA or win_rate <= WIN_RATE_ANTIREGLA):
                return
            # validar en holdout: aplicar condiciones
            mask = np.ones(len(X_hold), dtype=bool)
            for feat, op, thr in condiciones:
                col = X_hold[feat].values
                mask &= (col <= thr) if op == "<=" else (col > thr)
            n_hold = int(mask.sum())
            wr_hold = float(y_hold[mask].mean()) if n_hold else None
            reglas.append(
                {
                    "condiciones": condiciones,
                    "soporte": n,
                    "win_rate": win_rate,
                    "soporte_hold": n_hold,
                    "win_rate_hold": wr_hold,
                    "tipo": "REGLA" if win_rate >= WIN_RATE_REGLA else "ANTI-REGLA",
                }
            )
            return
        feat = feature_names[tree.feature[nodo]]
        thr = float(tree.threshold[nodo])
        _recorrer(tree.children_left[nodo], condiciones + [(feat, "<=", thr)])
        _recorrer(tree.children_right[nodo], condiciones + [(feat, ">", thr)])

    _recorrer(0, [])
    return reglas


def _condicion_legible(feat: str, op: str, thr: float) -> str:
    # Las dummies one-hot ("regimen=RANGO_LATERAL") se leen como pertenencia
    if "=" in feat:
        base, valor = feat.split("=", 1)
        return f"{base} {'≠' if op == '<=' else '='} {valor}"
    return f"{feat} {op} {thr:.2f}"


def entrenar_y_extraer(df):
    """Ajusta el árbol sobre el 80% temporal y extrae las reglas candidatas
    (lógica pura, reutilizable). Devuelve (reglas, X, y, corte): X es el
    DataFrame dummificado completo y corte el índice train/holdout, para que
    otros módulos (p.ej. training.minar_ideas) validen SOLO sobre el 20%
    fuera-de-muestra que el árbol nunca vio."""
    import pandas as pd
    from sklearn.tree import DecisionTreeClassifier

    X = pd.get_dummies(df.drop(columns=["ret_30m", "win"]), columns=_CATEGORICAS, prefix_sep="=")
    y = df["win"]

    # Split temporal: 80% train / 20% holdout (los datos vienen ordenados)
    corte = int(len(df) * 0.8)
    X_tr, X_hold = X.iloc[:corte], X.iloc[corte:]
    y_tr, y_hold = y.iloc[:corte], y.iloc[corte:]

    arbol = DecisionTreeClassifier(
        max_depth=4,
        min_samples_leaf=MIN_SOPORTE_HOJA,
        class_weight="balanced",
        random_state=42,
    )
    arbol.fit(X_tr, y_tr)

    reglas = _extraer_reglas(arbol, list(X.columns), X_hold, y_hold.values)
    return reglas, X, y, corte


def descubrir(min_muestras: int = MIN_MUESTRAS) -> dict:
    """Entrena el árbol y escribe las reglas candidatas al vault.
    Devuelve dict con estado ('insuficiente'/'sin_reglas'/'ok') y métricas."""
    df = _cargar_dataset()
    n = 0 if df is None else len(df)
    if df is None or n < min_muestras:
        logger.info("Descubridor: datos insuficientes (%d/%d señales etiquetadas)", n, min_muestras)
        return {"estado": "insuficiente", "muestras": n, "necesarias": min_muestras}

    reglas, _X, y, _corte = entrenar_y_extraer(df)
    base_rate = float(y.mean())

    resultado = {
        "estado": "ok" if reglas else "sin_reglas",
        "muestras": n,
        "base_rate": base_rate,
        "reglas": reglas,
    }
    _escribir_vault(resultado)
    logger.info(
        "Descubridor: %d muestras, base rate %.0f%%, %d reglas candidatas",
        n,
        base_rate * 100,
        len(reglas),
    )
    return resultado


def _escribir_vault(resultado: dict):
    vault = _vault_path()
    if vault is None:
        return
    destino = vault / "Patrones" / "patrones-descubiertos.md"
    destino.parent.mkdir(parents=True, exist_ok=True)

    hoy = datetime.utcnow().strftime("%Y-%m-%d")
    lineas = [
        "# Patrones descubiertos (automático)",
        "",
        f"Última actualización: {hoy} | Muestras: {resultado['muestras']} | "
        f"Win rate base: {resultado.get('base_rate', 0):.0%} "
        f"(win = retorno >{UMBRAL_WIN_PTS:.0f} pts a 30 min en la dirección del candidato)",
        "",
        "> Reglas CANDIDATAS extraídas por árbol de decisión de las señales",
        "> contrafactuales etiquetadas. NO están activas: requieren revisión",
        "> humana antes de convertirse en estrategia o filtro. La validación",
        "> holdout usa el último 20% temporal de los datos.",
        "",
    ]
    if not resultado.get("reglas"):
        lineas.append("*Sin reglas con soporte y win rate suficientes todavía.*")
    for i, r in enumerate(resultado.get("reglas", []), 1):
        conds = " Y ".join(_condicion_legible(f, o, t) for f, o, t in r["condiciones"])
        wr_h = f"{r['win_rate_hold']:.0%}" if r["win_rate_hold"] is not None else "sin datos"
        lineas += [
            f"## {r['tipo']} {i}",
            f"- **Si:** {conds}",
            f"- Win rate (train): {r['win_rate']:.0%} con {r['soporte']} muestras",
            f"- Win rate (holdout): {wr_h} con {r['soporte_hold']} muestras",
            "- Estado: ⏳ pendiente de revisión humana",
            "",
        ]
    destino.write_text("\n".join(lineas), encoding="utf-8")
    logger.info("Descubridor: reglas escritas en Patrones/patrones-descubiertos.md")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    r = descubrir()
    print(json.dumps({k: v for k, v in r.items() if k != "reglas"}, indent=2))
    for regla in r.get("reglas", []):
        print(
            regla["tipo"],
            " Y ".join(_condicion_legible(f, o, t) for f, o, t in regla["condiciones"]),
            f"wr={regla['win_rate']:.0%} n={regla['soporte']} "
            f"| hold wr={regla['win_rate_hold']} n={regla['soporte_hold']}",
        )
