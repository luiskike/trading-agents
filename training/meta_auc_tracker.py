"""
Mini-job de EVOLUCIÓN DEL AUC del meta-modelo Apex.

Mide periódicamente si el meta-modelo (que predice si una señal será "apex_safe":
ganadora y sin romper reglas Apex) gana poder predictivo a medida que la sombra
acumula operaciones EN VIVO. A diferencia de meta_labeling_prototype.py (que usa
el backtest estático de 2,216 trades), aquí el dataset CRECE con cada operación
autónoma cerrada — por eso el AUC puede evolucionar.

Registra cada corrida en storage/meta_auc_historia.json y actualiza la nota
Obsidian Wiki/evolucion-meta-modelo.md. Compuerta: no conectar el filtro a la
decisión en vivo hasta AUC >= 0.55 (ver Wiki/plan-transicion-apex, Etapa 3).

No requiere dependencias nuevas (pandas + sklearn, ya en requirements.txt).
"""

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from data.db import apex_shadow_recalcular, connect, crear_tablas  # noqa: E402

logger = logging.getLogger("ATLAS")

HIST_PATH = BASE / "storage" / "meta_auc_historia.json"
VAULT_NOTE = Path("C:/ATLAS-Knowledge/Wiki/evolucion-meta-modelo.md")
MIN_TRADES = 40  # mínimo para un split temporal con sentido
AUC_GATE = 0.55  # umbral para considerar conectar el filtro en vivo


def _cargar_dataset() -> pd.DataFrame:
    """Une trades autónomos cerrados con sus features sombra pre-trade."""
    crear_tablas()  # aplica migraciones (columnas pre-trade) si faltan
    apex_shadow_recalcular()  # asegura filas frescas en apex_shadow_trades
    with connect() as conn:
        rows = conn.execute(
            "SELECT t.id, t.fecha_apertura, t.direccion, t.pnl, t.contexto_mercado, "
            "s.margen_pre, s.daily_loss_pre, s.progreso_pre, "
            "s.breach_trailing, s.breach_dll "
            "FROM trades t JOIN apex_shadow_trades s ON s.trade_id = t.id "
            "WHERE t.autonoma=1 AND t.fecha_cierre IS NOT NULL AND t.pnl IS NOT NULL "
            "ORDER BY t.fecha_apertura ASC"
        ).fetchall()
    recs = []
    for tid, fap, direccion, pnl, ctx, margen, dloss, prog, br_tr, br_dll in rows:
        regimen = "DESCONOCIDO"
        try:
            regimen = (json.loads(ctx) or {}).get("regimen", "DESCONOCIDO")
        except Exception:
            pass
        try:
            dt = datetime.fromisoformat(fap)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
        except Exception:
            dt = None
        pnl = float(pnl or 0.0)
        ganadora = int(pnl > 0)
        apex_safe = int(ganadora and not br_tr and not br_dll)
        recs.append(
            {
                "id": tid,
                "ts": dt,
                "es_buy": int(direccion == "BUY"),
                "hora": dt.hour if dt else 0,
                "dia_semana": dt.weekday() if dt else 0,
                "regimen": regimen,
                "sh_margen_pre": float(margen or 0.0),
                "sh_daily_loss_pre": float(dloss or 0.0),
                "sh_progreso_pre": float(prog or 0.0),
                "ganadora": ganadora,
                "apex_safe": apex_safe,
            }
        )
    return pd.DataFrame(recs)


def _auc_temporal(df: pd.DataFrame, target: str) -> float | None:
    """Entrena RF con split temporal 70/30 y devuelve AUC en test (o None)."""
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import roc_auc_score

    feat = df.drop(columns=["id", "ts", "ganadora", "apex_safe"])
    feat = pd.get_dummies(feat, columns=["regimen"], prefix="reg")
    y = df[target].astype(int)
    n = len(df)
    corte = int(n * 0.70)
    Xtr, Xte = feat.iloc[:corte], feat.iloc[corte:]
    ytr, yte = y.iloc[:corte], y.iloc[corte:]
    if ytr.nunique() < 2 or yte.nunique() < 2 or len(Xte) < 8:
        return None
    clf = RandomForestClassifier(
        n_estimators=300, max_depth=4, min_samples_leaf=10, class_weight="balanced", random_state=42
    )
    clf.fit(Xtr, ytr)
    proba = clf.predict_proba(Xte)[:, 1]
    return round(float(roc_auc_score(yte, proba)), 4)


def evaluar_y_registrar() -> dict:
    df = _cargar_dataset()
    n = len(df)
    snap = {
        "fecha": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "n_trades": n,
        "apex_safe_rate": round(df["apex_safe"].mean(), 3) if n else None,
        "breaches": int((df["apex_safe"] == 0).sum()) if n else 0,
        "auc_ganadora": None,
        "auc_apex_safe": None,
        "suficiente_data": False,
        "supera_gate": False,
    }
    if n >= MIN_TRADES:
        try:
            snap["auc_ganadora"] = _auc_temporal(df, "ganadora")
            snap["auc_apex_safe"] = _auc_temporal(df, "apex_safe")
            snap["suficiente_data"] = snap["auc_apex_safe"] is not None
            if snap["auc_apex_safe"] is not None:
                snap["supera_gate"] = snap["auc_apex_safe"] >= AUC_GATE
        except Exception as exc:
            logger.warning("meta_auc evaluar: %s", exc)
    _append_historia(snap)
    _escribir_nota(snap)
    return snap


def _append_historia(snap: dict):
    hist = []
    if HIST_PATH.exists():
        try:
            hist = json.loads(HIST_PATH.read_text(encoding="utf-8"))
        except Exception:
            hist = []
    hist.append(snap)
    HIST_PATH.write_text(json.dumps(hist, indent=2), encoding="utf-8")


def _escribir_nota(snap: dict):
    if not VAULT_NOTE.parent.exists():
        return
    hist = []
    if HIST_PATH.exists():
        try:
            hist = json.loads(HIST_PATH.read_text(encoding="utf-8"))
        except Exception:
            hist = []
    filas = []
    for h in hist[-30:]:
        ag = h.get("auc_ganadora")
        asf = h.get("auc_apex_safe")
        ag_s = f"{ag:.3f}" if isinstance(ag, (int, float)) else "—"
        as_s = f"{asf:.3f}" if isinstance(asf, (int, float)) else "—"
        gate = "✅" if h.get("supera_gate") else ("⏳" if h.get("suficiente_data") else "—")
        filas.append(
            f"| {h['fecha']} | {h['n_trades']} | {ag_s} | {as_s} | "
            f"{h.get('apex_safe_rate')} | {gate} |"
        )
    ult = hist[-1] if hist else snap
    estado = (
        "✅ supera el gate — evaluar conectar el filtro en vivo"
        if ult.get("supera_gate")
        else (
            "⏳ con datos pero AUC < 0.55 — seguir acumulando"
            if ult.get("suficiente_data")
            else f"📊 datos insuficientes ({ult['n_trades']}/{MIN_TRADES})"
        )
    )
    contenido = f"""# Evolución del meta-modelo (sombra Apex)

> Generado por `training/meta_auc_tracker.py` (job semanal). Mide si el meta-modelo
> que predice operaciones **apex_safe** (ganadora y sin romper reglas Apex) gana
> poder predictivo a medida que la sombra acumula trades en vivo.
> **Compuerta:** no conectar el filtro a la decisión en vivo hasta **AUC ≥ {AUC_GATE}**.
> Ver [[plan-transicion-apex]] (Etapa 3).

**Estado actual:** {estado}

| Fecha | N trades | AUC ganadora | AUC apex_safe | apex_safe_rate | Gate |
|-------|----------|--------------|---------------|----------------|------|
{chr(10).join(filas) if filas else "| — | 0 | — | — | — | — |"}

## Cómo leerlo
- **AUC apex_safe** es la métrica clave: 0.5 = azar; objetivo ≥ {AUC_GATE}.
- Si sube de forma sostenida al crecer N, acumular datos está funcionando.
- Si se estanca cerca de 0.5 con N alto, hacen falta mejores features, no más datos.
"""
    VAULT_NOTE.write_text(contenido, encoding="utf-8")


if __name__ == "__main__":
    s = evaluar_y_registrar()
    print(json.dumps(s, indent=2, ensure_ascii=False))
