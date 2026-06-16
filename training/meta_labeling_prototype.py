"""
Prototipo de Meta-Labeling (Lopez de Prado, "Advances in Financial ML").

Idea: el modelo primario (LSTM + score_tec + reglas de SignalAgent) ya decide
la DIRECCION (BUY/SELL). Aqui entrenamos un modelo SECUNDARIO que predice si
esa senal especifica va a ser GANADORA o no (el "label" ya viene del cierre
triple-barrier — stop/take/trailing/cambio de tendencia — que ya simula
training/backtesting.py). Si el meta-modelo dice "no", se descarta el trade
(no se cambia la direccion, solo se decide si tomarlo).

Usa los 2,216 trades simulados de storage/backtest_results_extendido_2019_2026.json
(8 anios, 2019-2026) con split temporal (train: 2019-2023, test: 2024-2026)
para evitar look-ahead bias.

No requiere dependencias nuevas (pandas + sklearn, ya en requirements.txt).
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

BASE = Path(__file__).parent.parent
RESULTS_PATH = BASE / "storage" / "backtest_results_extendido_2019_2026.json"


def cargar_trades() -> pd.DataFrame:
    with open(RESULTS_PATH) as f:
        data = json.load(f)
    df = pd.DataFrame(data["trades"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)
    df["hora"] = df["timestamp"].dt.hour
    df["dia_semana"] = df["timestamp"].dt.dayofweek
    return df


def agregar_shadow(df: pd.DataFrame, cuenta: float = 50000.0,
                   trailing: float = 2000.0, dll: float = 1000.0,
                   lock_buffer: float = 100.0) -> pd.DataFrame:
    """Reconstruye la curva de equity de una cuenta Apex sobre la SECUENCIA de
    trades y añade columnas SOMBRA. Distingue:
      - features PRE-trade (conocidas al ENTRAR, sin look-ahead): margen al
        trailing, pérdida del día acumulada, progreso al objetivo.
      - etiqueta POST-trade: apex_safe (ganadora, no causó breach, no pérdida
        catastrófica) — lo que queremos que el meta-modelo aprenda a elegir.
    Mismo criterio que el modo sombra en vivo (data/db.py)."""
    df = df.copy()
    techo = cuenta + lock_buffer
    equity = cuenta
    peak = cuenta
    daily = {}
    margen_pre, dloss_pre, prog_pre = [], [], []
    causo_breach, apex_safe = [], []
    for _, row in df.iterrows():
        pnl = float(row["pnl_usd"])
        dia = row["timestamp"].strftime("%Y-%m-%d")
        threshold = min(peak - trailing, techo)
        # Features conocidas ANTES de tomar el trade
        margen_pre.append(round(equity - threshold, 2))
        dloss_pre.append(round(daily.get(dia, 0.0), 2))
        prog_pre.append(round(equity - cuenta, 2))
        # Resultado del trade
        equity_after = equity + pnl
        breach = (equity_after <= threshold)
        daily[dia] = daily.get(dia, 0.0) + pnl
        breach_dll = daily[dia] <= -dll
        safe = bool(row["ganadora"]) and not breach and not breach_dll and pnl > -dll
        causo_breach.append(int(breach or breach_dll))
        apex_safe.append(int(safe))
        equity = equity_after
        if equity > peak:
            peak = equity
    df["sh_margen_trailing"] = margen_pre
    df["sh_daily_loss_prev"] = dloss_pre
    df["sh_progreso_obj"] = prog_pre
    df["causo_breach"] = causo_breach
    df["apex_safe"] = apex_safe
    return df


def construir_features(df: pd.DataFrame, incluir_shadow: bool = True) -> tuple[pd.DataFrame, pd.Series]:
    X = pd.DataFrame(index=df.index)
    X["score_tec"] = df["score_tec"]
    X["prob"] = df["prob"]
    X["es_buy"] = (df["direccion"] == "BUY").astype(int)
    X["hora"] = df["hora"]
    X["dia_semana"] = df["dia_semana"]
    # one-hot del regimen de mercado
    regimenes = pd.get_dummies(df["regimen"], prefix="reg")
    X = pd.concat([X, regimenes], axis=1)
    # Features SOMBRA conocidas al entrar (sin look-ahead): estado de riesgo
    # de la cuenta Apex justo antes de tomar el trade.
    if incluir_shadow and "sh_margen_trailing" in df.columns:
        X["sh_margen_trailing"] = df["sh_margen_trailing"]
        X["sh_daily_loss_prev"] = df["sh_daily_loss_prev"]
        X["sh_progreso_obj"] = df["sh_progreso_obj"]
    y = df["ganadora"].astype(int)
    return X, y


def evaluar_pnl(df_subset: pd.DataFrame) -> dict:
    n = len(df_subset)
    if n == 0:
        return {"n_ops": 0, "win_rate_pct": None, "pnl_total_usd": 0.0}
    wins = df_subset[df_subset["ganadora"]]
    return {
        "n_ops": n,
        "win_rate_pct": round(len(wins) / n * 100, 2),
        "pnl_total_usd": round(df_subset["pnl_usd"].sum(), 2),
    }


def _entrenar_evaluar(df, X, y, target_name, cutoff):
    """Entrena el meta-modelo con un target dado y devuelve (clf, df_test con
    meta_proba, auc, X.columns)."""
    train_mask = df["timestamp"] < cutoff
    test_mask = ~train_mask
    X_train, y_train = X[train_mask], y[train_mask]
    X_test, y_test = X[test_mask], y[test_mask]
    clf = RandomForestClassifier(
        n_estimators=300, max_depth=4, min_samples_leaf=20,
        class_weight="balanced", random_state=42,
    )
    clf.fit(X_train, y_train)
    proba = clf.predict_proba(X_test)[:, 1]
    auc = roc_auc_score(y_test, proba) if y_test.nunique() > 1 else float("nan")
    return clf, proba, auc, y_train.mean()


def main():
    print("=" * 64)
    print("META-LABELING + SOMBRA APEX — filtro entrenable sobre senales ATLAS")
    print("=" * 64)

    df = cargar_trades()
    df = agregar_shadow(df)
    print(f"\nTotal trades cargados: {len(df)}")
    print(f"Periodo: {df['timestamp'].min().date()} -> {df['timestamp'].max().date()}")
    print(f"Trades que causaron breach Apex (curva sombra): "
          f"{int(df['causo_breach'].sum())} ({df['causo_breach'].mean()*100:.1f}%)")
    print(f"Trades 'apex_safe' (ganadora y sin romper reglas): "
          f"{int(df['apex_safe'].sum())} ({df['apex_safe'].mean()*100:.1f}%)")

    cutoff = pd.Timestamp("2024-01-01", tz=df["timestamp"].dt.tz)
    test_mask = df["timestamp"] >= cutoff
    df_test = df[test_mask].copy()

    # ── Experimento 1: target=ganadora, SIN vs CON features sombra ────────────
    print("\n" + "=" * 64)
    print("EXPERIMENTO 1 — ¿las features sombra mejoran el filtro de ganadoras?")
    print("=" * 64)
    X_base, y = construir_features(df, incluir_shadow=False)
    _, _, auc_base, _ = _entrenar_evaluar(df, X_base, y, "ganadora", cutoff)
    X_sh, y = construir_features(df, incluir_shadow=True)
    clf_sh, proba_sh, auc_sh, base_rate = _entrenar_evaluar(df, X_sh, y, "ganadora", cutoff)
    print(f"AUC sin features sombra: {auc_base:.3f}")
    print(f"AUC con features sombra: {auc_sh:.3f}  "
          f"(Δ {auc_sh - auc_base:+.3f})")
    imp = pd.Series(clf_sh.feature_importances_, index=X_sh.columns).sort_values(ascending=False)
    print("\nImportancia de features (top 8):")
    for feat, v in imp.head(8).items():
        print(f"  {feat:<28} {v:.3f}")

    # ── Experimento 2: target=apex_safe (la sombra ALIMENTA el label) ─────────
    print("\n" + "=" * 64)
    print("EXPERIMENTO 2 — meta-modelo entrenado para elegir trades APEX-SAFE")
    print("=" * 64)
    y_safe = df["apex_safe"].astype(int)
    clf2, proba2, auc2, base2 = _entrenar_evaluar(df, X_sh, y_safe, "apex_safe", cutoff)
    print(f"AUC (predecir apex_safe, test 2024-2026): {auc2:.3f}")

    df_test["meta_proba"] = proba2
    # Umbral = mediana de las probas del test → aprueba la mitad mejor (un umbral
    # = base_rate aprobaba todo cuando la clase positiva es minoritaria).
    umbral = float(pd.Series(proba2).median())
    aprob = df_test[df_test["meta_proba"] >= umbral]
    rech  = df_test[df_test["meta_proba"] < umbral]
    print(f"\nUmbral de aprobacion (mediana): prob_apex_safe >= {umbral:.3f}")
    print("\n" + "-" * 64)
    print(f"{'Conjunto':<28}{'Ops':>6}{'WinRate':>9}{'PnL':>13}{'Breaches':>9}")
    print("-" * 64)
    for nombre, sub in [
        ("Test sin filtro (baseline)", df_test),
        ("Test CON meta-filtro Apex",  aprob),
        ("Rechazados",                 rech),
    ]:
        r = evaluar_pnl(sub)
        wr = f"{r['win_rate_pct']:.1f}%" if r["win_rate_pct"] is not None else "-"
        br = int(sub["causo_breach"].sum()) if len(sub) else 0
        print(f"{nombre:<28}{r['n_ops']:>6}{wr:>9}{r['pnl_total_usd']:>+13,.2f}{br:>9}")
    print("-" * 64)

    print("""
Interpretacion:
- Exp 1: si el AUC sube al añadir las features sombra, el estado de riesgo Apex
  (margen al trailing, perdida del dia, progreso) ayuda a filtrar ganadoras.
- Exp 2: si "CON meta-filtro Apex" reduce los Breaches y mantiene/mejora el PnL,
  el meta-modelo aprende a EVITAR las operaciones que romperian reglas Apex —
  que es el objetivo de alimentarlo con la sombra.
- Sigue siendo un PROTOTIPO (no en produccion). Con AUC ~0.5 hace falta mas data;
  re-ejecutar a medida que la sombra acumula trades en vivo.
""")


if __name__ == "__main__":
    main()
