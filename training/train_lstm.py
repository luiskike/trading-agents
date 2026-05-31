import sys
import json
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import LSTM, Dense, Dropout
from tensorflow.keras.callbacks import EarlyStopping

from data.yfinance_loader import cargar_dataframe
from data.features import calcular_features, WINDOW_LSTM, FEATURE_COLS
from data.db import connect

MODEL_PATH  = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
FUTURE_WIN  = 1       # períodos adelante para la etiqueta (1h = próxima vela)
THRESHOLD   = 0.0     # dirección pura: 1=sube cualquier cantidad, 0=baja/plano


# ── Preparación de datos ─────────────────────────────────────────────────────

def preparar_datos():
    print("Cargando velas horarias (1h)...")
    raw = cargar_dataframe(12000, interval="1h")   # carga todas las disponibles
    print(f"  Filas cargadas: {len(raw)}")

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

    print(f"  Muestras válidas: {len(feats)}")
    if len(feats) < WINDOW_LSTM + 50:
        print(f"\nERROR: Datos insuficientes ({len(feats)} filas). "
              f"Ejecuta primero:\n"
              f"  python -c \"from data.yfinance_loader import "
              f"descargar_historico_intradiario; descargar_historico_intradiario()\"")
        sys.exit(1)
    counts = y_raw.value_counts().to_dict()
    total  = len(y_raw)
    print(f"  Clases  baja/plano: {counts.get(0,0)} ({counts.get(0,0)/total:.1%})  "
          f"sube: {counts.get(1,0)} ({counts.get(1,0)/total:.1%})")

    # Ventanas deslizantes
    vals   = feats.values
    labels = y_raw.values
    X, y   = [], []
    for i in range(WINDOW_LSTM, len(vals)):
        X.append(vals[i - WINDOW_LSTM:i])
        y.append(labels[i])

    X = np.array(X, dtype=np.float32)
    y = np.array(y, dtype=np.float32)
    print(f"  Shape X: {X.shape}  Shape y: {y.shape}")

    # División temporal estricta 70 / 15 / 15
    n       = len(X)
    n_train = int(n * 0.70)
    n_val   = int(n * 0.15)

    X_train, y_train = X[:n_train],              y[:n_train]
    X_val,   y_val   = X[n_train:n_train+n_val], y[n_train:n_train+n_val]
    X_test,  y_test  = X[n_train+n_val:],        y[n_train+n_val:]

    print(f"  Train: {len(X_train)} | Val: {len(X_val)} | Test: {len(X_test)}")
    return X_train, y_train, X_val, y_val, X_test, y_test


# ── Arquitectura ─────────────────────────────────────────────────────────────

def construir_modelo(n_features):
    model = Sequential([
        LSTM(64, return_sequences=True, input_shape=(WINDOW_LSTM, n_features)),
        Dropout(0.2),
        LSTM(32),
        Dropout(0.2),
        Dense(16, activation="relu"),
        Dense(1,  activation="sigmoid"),
    ])
    model.compile(
        optimizer="adam",
        loss="binary_crossentropy",
        metrics=["accuracy"],
    )
    return model


# ── Métricas en SQLite ───────────────────────────────────────────────────────

def guardar_metricas(acc_test, acc_dir):
    metricas = {
        "accuracy_test":        round(float(acc_test), 4),
        "accuracy_direccional": round(float(acc_dir),  4),
        "fecha_entrenamiento":  datetime.utcnow().isoformat(),
    }
    with connect() as conn:
        conn.execute(
            "UPDATE model_versions SET activo=0 WHERE agent_name='PredictionAgent'"
        )
        conn.execute(
            "INSERT INTO model_versions "
            "(agent_name, ruta_archivo, fecha_entrenamiento, metricas_json, activo) "
            "VALUES (?, ?, ?, ?, 1)",
            ("PredictionAgent", str(MODEL_PATH),
             datetime.utcnow().isoformat(), json.dumps(metricas)),
        )
    print(f"Métricas guardadas en model_versions.")


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 55)
    print("ENTRENAMIENTO LSTM — NQ Futures (datos horarios)")
    print("=" * 55)

    X_train, y_train, X_val, y_val, X_test, y_test = preparar_datos()

    print("\nConstruyendo modelo...")
    model = construir_modelo(X_train.shape[2])
    model.summary()

    early_stop = EarlyStopping(
        monitor="val_loss",
        patience=15,
        restore_best_weights=True,
        verbose=1,
    )

    print("\nEntrenando (max 100 epochs, EarlyStopping patience=15)...")
    model.fit(
        X_train, y_train,
        validation_data=(X_val, y_val),
        epochs=100,
        batch_size=32,
        callbacks=[early_stop],
        verbose=1,
    )

    # Evaluación
    _, acc_test = model.evaluate(X_test, y_test, verbose=0)
    y_pred      = (model.predict(X_test, verbose=0) > 0.5).astype(int).flatten()
    acc_dir     = float(np.mean(y_pred == y_test.astype(int)))

    print(f"\n{'='*55}")
    print(f"  Accuracy en test      : {acc_test:.4f}  ({acc_test:.1%})")
    print(f"  Accuracy direccional  : {acc_dir:.4f}  ({acc_dir:.1%})")
    print(f"{'='*55}")

    # Guardar modelo
    MODEL_PATH.parent.mkdir(exist_ok=True)
    model.save(str(MODEL_PATH))
    print(f"Modelo guardado en: {MODEL_PATH}")

    guardar_metricas(acc_test, acc_dir)


if __name__ == "__main__":
    main()
