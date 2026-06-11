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
    df["hora"] = df["timestamp"].dt.hour
    df["dia_semana"] = df["timestamp"].dt.dayofweek
    return df


def construir_features(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    X = pd.DataFrame(index=df.index)
    X["score_tec"] = df["score_tec"]
    X["prob"] = df["prob"]
    X["es_buy"] = (df["direccion"] == "BUY").astype(int)
    X["hora"] = df["hora"]
    X["dia_semana"] = df["dia_semana"]
    # one-hot del regimen de mercado
    regimenes = pd.get_dummies(df["regimen"], prefix="reg")
    X = pd.concat([X, regimenes], axis=1)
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


def main():
    print("=" * 60)
    print("PROTOTIPO META-LABELING — filtro entrenable sobre senales ATLAS")
    print("=" * 60)

    df = cargar_trades()
    print(f"\nTotal trades cargados: {len(df)}")
    print(f"Periodo: {df['timestamp'].min().date()} -> {df['timestamp'].max().date()}")

    X, y = construir_features(df)

    # Split temporal: train 2019-2023, test 2024-2026 (sin look-ahead)
    cutoff = pd.Timestamp("2024-01-01", tz=df["timestamp"].dt.tz)
    train_mask = df["timestamp"] < cutoff
    test_mask = ~train_mask

    X_train, y_train = X[train_mask], y[train_mask]
    X_test, y_test = X[test_mask], y[test_mask]
    df_train, df_test = df[train_mask], df[test_mask]

    print(f"\nTrain (2019-2023): {len(X_train)} trades, "
          f"win rate {y_train.mean()*100:.1f}%")
    print(f"Test  (2024-2026): {len(X_test)} trades, "
          f"win rate {y_test.mean()*100:.1f}%")

    # Modelo secundario: probabilidad de que la senal sea ganadora
    clf = RandomForestClassifier(
        n_estimators=300, max_depth=4, min_samples_leaf=20,
        class_weight="balanced", random_state=42,
    )
    clf.fit(X_train, y_train)

    proba_test = clf.predict_proba(X_test)[:, 1]
    auc = roc_auc_score(y_test, proba_test)
    print(f"\nAUC meta-modelo (test 2024-2026): {auc:.3f}  "
          f"(0.5 = no mejor que azar)")

    # Importancia de features
    importancias = pd.Series(clf.feature_importances_, index=X.columns)
    importancias = importancias.sort_values(ascending=False)
    print("\nImportancia de features (top 8):")
    for feat, imp in importancias.head(8).items():
        print(f"  {feat:<28} {imp:.3f}")

    # Comparacion: tomar TODAS las senales vs solo las que el meta-modelo
    # aprueba (umbral = win rate base, calibrado en train)
    base_rate = y_train.mean()
    print(f"\nUmbral de aprobacion del meta-modelo: prob >= {base_rate:.3f} "
          f"(win rate historico en train)")

    df_test = df_test.copy()
    df_test["meta_proba"] = proba_test
    aprobados = df_test[df_test["meta_proba"] >= base_rate]
    rechazados = df_test[df_test["meta_proba"] < base_rate]

    print("\n" + "-" * 60)
    print(f"{'Conjunto':<28}{'Ops':>6}{'WinRate':>10}{'PnL':>14}")
    print("-" * 60)
    for nombre, sub in [
        ("Test sin filtro (baseline)", df_test),
        ("Test CON meta-filtro",       aprobados),
        ("Rechazados por meta-filtro", rechazados),
    ]:
        r = evaluar_pnl(sub)
        wr = f"{r['win_rate_pct']:.1f}%" if r["win_rate_pct"] is not None else "-"
        print(f"{nombre:<28}{r['n_ops']:>6}{wr:>10}{r['pnl_total_usd']:>+14,.2f}")
    print("-" * 60)

    print("""
Interpretacion:
- Si "Test CON meta-filtro" tiene mejor PnL/win-rate que el baseline, y
  "Rechazados" tiene PnL negativo o muy bajo, el meta-modelo esta detectando
  patrones reales (ej. evitar TENDENCIA_ALCISTA_FUERTE).
- AUC cercano a 0.5 = el modelo no aporta nada (posible con pocos datos:
  solo ~1,700 trades de train). Esto es un PROTOTIPO -- no se usa en
  produccion. Sirve para decidir si vale la pena seguir esta linea cuando
  haya mas datos.
""")


if __name__ == "__main__":
    main()
