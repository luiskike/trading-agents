import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.utils.class_weight import compute_class_weight
from tensorflow.keras.callbacks import EarlyStopping
from tensorflow.keras.layers import LSTM, Dense, Dropout
from tensorflow.keras.models import Sequential

from data.db import connect
from data.features import WINDOW_LSTM, calcular_features
from data.yfinance_loader import cargar_dataframe

MODEL_PATH = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
FUTURE_WIN = 1  # períodos adelante para la etiqueta (1h = próxima vela)
THRESHOLD = 0.002  # 0.2% = ~4 pts NQ: ignora ruido, solo etiqueta movimientos reales


# ── Fuente de datos ───────────────────────────────────────────────────────────


def _cargar_desde_csv(csv_paths: list[str]) -> pd.DataFrame:
    """Carga uno o más CSVs de Databento (1m), los concatena y resamplea a 1h
    para mantener la misma arquitectura LSTM (FUTURE_WIN=1 = predicción
    siguiente hora)."""
    dfs = []
    for csv_path in csv_paths:
        ruta = Path(csv_path)
        if not ruta.exists():
            print(f"ERROR: no se encontró {csv_path}")
            sys.exit(1)

        print(f"Cargando CSV Databento: {ruta.name}")
        df = pd.read_csv(ruta)
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.set_index("timestamp").sort_index()
        print(f"  Velas 1m cargadas:   {len(df):,}  ({df.index[0]} -> {df.index[-1]})")
        dfs.append(df)

    df = pd.concat(dfs).sort_index()
    df = df[~df.index.duplicated(keep="first")]
    print(f"  Total velas 1m:      {len(df):,}")
    print(f"  Rango total:         {df.index[0]} -> {df.index[-1]}")

    # Resample 1m → 1h (OHLCV)
    df_1h = (
        df.resample("1h")
        .agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }
        )
        .dropna()
    )

    # Eliminar horas con volumen 0 (cierre de mercado overnight vacío)
    df_1h = df_1h[df_1h["volume"] > 0]
    print(f"  Velas 1h tras resample: {len(df_1h):,}")
    return df_1h


def _cargar_desde_sqlite() -> pd.DataFrame:
    print("Cargando velas horarias desde SQLite (1h)...")
    df = cargar_dataframe(12000, interval="1h")
    print(f"  Filas cargadas: {len(df)}")
    return df


# ── Preparación de datos ─────────────────────────────────────────────────────


def preparar_datos(csv_paths: list[str] | None = None):
    raw = _cargar_desde_csv(csv_paths) if csv_paths else _cargar_desde_sqlite()

    feats = calcular_features(raw)

    # Etiqueta: retorno logarítmico a FUTURE_WIN períodos adelante
    close = raw["close"].reindex(feats.index)
    future_ret = np.log(close.shift(-FUTURE_WIN) / close)
    y_raw = (future_ret > THRESHOLD).astype(int)

    # Eliminar los últimos FUTURE_WIN (shift negativo genera NaN al final)
    feats = feats.iloc[:-FUTURE_WIN]
    y_raw = y_raw.iloc[:-FUTURE_WIN]

    # Eliminar NaNs del inicio (features que necesitan warm-up)
    valid = feats.notna().all(axis=1) & y_raw.notna()
    feats = feats[valid]
    y_raw = y_raw[valid]

    print(f"  Muestras válidas: {len(feats):,}")
    if len(feats) < WINDOW_LSTM + 50:
        print(f"ERROR: Datos insuficientes ({len(feats)} filas).")
        sys.exit(1)

    counts = y_raw.value_counts().to_dict()
    total = len(y_raw)
    print(
        f"  Clase baja/plano: {counts.get(0, 0):,} ({counts.get(0, 0) / total:.1%})  "
        f"sube: {counts.get(1, 0):,} ({counts.get(1, 0) / total:.1%})"
    )

    # Ventanas deslizantes
    vals = feats.values
    labels = y_raw.values
    X, y = [], []
    for i in range(WINDOW_LSTM, len(vals)):
        X.append(vals[i - WINDOW_LSTM : i])
        y.append(labels[i])

    X = np.array(X, dtype=np.float32)
    y = np.array(y, dtype=np.float32)
    print(f"  Shape X: {X.shape}  Shape y: {y.shape}")

    # División temporal estricta 70 / 15 / 15
    n = len(X)
    n_train = int(n * 0.70)
    n_val = int(n * 0.15)

    X_train, y_train = X[:n_train], y[:n_train]
    X_val, y_val = X[n_train : n_train + n_val], y[n_train : n_train + n_val]
    X_test, y_test = X[n_train + n_val :], y[n_train + n_val :]

    print(f"  Train: {len(X_train):,} | Val: {len(X_val):,} | Test: {len(X_test):,}")
    return X_train, y_train, X_val, y_val, X_test, y_test


# ── Arquitectura ─────────────────────────────────────────────────────────────


def construir_modelo(n_features):
    l2 = tf.keras.regularizers.l2(1e-4)
    model = Sequential(
        [
            LSTM(
                128,
                return_sequences=True,
                kernel_regularizer=l2,
                recurrent_regularizer=l2,
                input_shape=(WINDOW_LSTM, n_features),
            ),
            Dropout(0.3),
            LSTM(64, kernel_regularizer=l2, recurrent_regularizer=l2),
            Dropout(0.3),
            Dense(32, activation="relu", kernel_regularizer=l2),
            Dense(1, activation="sigmoid"),
        ]
    )
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=5e-4),
        loss="binary_crossentropy",
        metrics=["accuracy"],
    )
    return model


# ── Mejor accuracy activo ─────────────────────────────────────────────────────


def _mejor_acc_actual() -> float:
    """Lee el accuracy del modelo activo desde model_versions."""
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT metricas_json FROM model_versions "
                "WHERE agent_name='PredictionAgent' AND activo=1 "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row and row[0]:
            return float(json.loads(row[0]).get("accuracy_test", 0.5237))
    except Exception:
        pass
    return 0.5237


# ── Métricas en SQLite ───────────────────────────────────────────────────────


def guardar_metricas(acc_test, acc_dir, fuente: str):
    metricas = {
        "accuracy_test": round(float(acc_test), 4),
        "accuracy_direccional": round(float(acc_dir), 4),
        "fecha_entrenamiento": datetime.utcnow().isoformat(),
        "fuente_datos": fuente,
    }
    with connect() as conn:
        conn.execute("UPDATE model_versions SET activo=0 WHERE agent_name='PredictionAgent'")
        conn.execute(
            "INSERT INTO model_versions "
            "(agent_name, ruta_archivo, fecha_entrenamiento, metricas_json, activo) "
            "VALUES (?, ?, ?, ?, 1)",
            (
                "PredictionAgent",
                str(MODEL_PATH),
                datetime.utcnow().isoformat(),
                json.dumps(metricas),
            ),
        )
    print("Metricas guardadas en model_versions.")


# ── Main ─────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="Entrena LSTM para predicción NQ")
    parser.add_argument(
        "--csv",
        type=str,
        nargs="+",
        default=None,
        help="Ruta(s) a CSV(s) de Databento (ohlcv-1m). Si no se pasa, usa SQLite.",
    )
    args = parser.parse_args()

    if args.csv:
        nombres = [Path(c).name for c in args.csv]
        fuente = "databento:" + "+".join(nombres) if len(nombres) > 1 else f"databento:{nombres[0]}"
    else:
        fuente = "sqlite:market_data"

    print("=" * 55)
    print("ENTRENAMIENTO LSTM — NQ Futures")
    print(f"Fuente: {fuente}")
    print("=" * 55)

    X_train, y_train, X_val, y_val, X_test, y_test = preparar_datos(args.csv)

    print("\nConstruyendo modelo...")
    model = construir_modelo(X_train.shape[2])
    model.summary()

    early_stop = EarlyStopping(
        monitor="val_loss",
        patience=20,
        restore_best_weights=True,
        verbose=1,
    )

    cw_vals = compute_class_weight("balanced", classes=np.array([0, 1]), y=y_train.astype(int))
    cw_dict = {0: float(cw_vals[0]), 1: float(cw_vals[1])}
    print(f"\nClass weights: DOWN={cw_dict[0]:.3f}  UP={cw_dict[1]:.3f}")

    print("Entrenando (max 150 epochs, EarlyStopping patience=20)...")
    model.fit(
        X_train,
        y_train,
        validation_data=(X_val, y_val),
        epochs=150,
        batch_size=128,
        class_weight=cw_dict,
        callbacks=[early_stop],
        verbose=1,
    )

    # Evaluación
    _, acc_test = model.evaluate(X_test, y_test, verbose=0)
    y_pred = (model.predict(X_test, verbose=0) > 0.5).astype(int).flatten()
    acc_dir = float(np.mean(y_pred == y_test.astype(int)))

    ACC_ANTERIOR = _mejor_acc_actual()
    delta = acc_test - ACC_ANTERIOR
    signo = "+" if delta >= 0 else ""

    print(f"\n{'=' * 55}")
    print(f"  Accuracy en test      : {acc_test:.4f}  ({acc_test:.1%})")
    print(f"  Accuracy direccional  : {acc_dir:.4f}  ({acc_dir:.1%})")
    print(f"  Mejor modelo activo   : {ACC_ANTERIOR:.4f}  ({ACC_ANTERIOR:.1%})")
    print(f"  Diferencia            : {signo}{delta:.4f}  ({signo}{delta:.1%})")
    print(f"  Fuente datos          : {fuente}")
    print(f"{'=' * 55}")

    MODEL_PATH.parent.mkdir(exist_ok=True)
    if acc_test > ACC_ANTERIOR:
        print("  MEJORA: guardando nuevo modelo como activo...")
        model.save(str(MODEL_PATH))
        print(f"  Modelo guardado en: {MODEL_PATH}")
        guardar_metricas(acc_test, acc_dir, fuente)
    else:
        print(f"  SIN MEJORA: modelo actual ({ACC_ANTERIOR:.1%}) se mantiene.")
        print("  Nuevo modelo NO guardado en disco.")


if __name__ == "__main__":
    main()
