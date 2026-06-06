import sys
import json
import shutil
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
from apscheduler.schedulers.blocking import BlockingScheduler

from data.yfinance_loader import cargar_dataframe
from data.features import calcular_features, WINDOW_LSTM
from data.db import connect

MODEL_PATH    = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
ARCHIVE_DIR   = Path(__file__).parent.parent / "models" / "archive"
FUTURE_WIN    = 1
THRESHOLD     = 0.0   # dirección pura: cualquier subida = 1
MIN_TRADES    = 20


def _acc_modelo_activo() -> float:
    with connect() as conn:
        row = conn.execute(
            "SELECT metricas_json FROM model_versions "
            "WHERE agent_name='PredictionAgent' AND activo=1 "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return 0.0
    metricas = json.loads(row[0])
    return float(metricas.get("accuracy_test", 0.0))


def _contar_trades_cerrados() -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchone()
    return int(row[0])


def _preparar_datos_enriquecidos():
    raw = cargar_dataframe(12000, interval="1h")
    feats = calcular_features(raw)

    close = raw["close"].reindex(feats.index)
    future_ret = np.log(close.shift(-FUTURE_WIN) / close)
    y_raw = (future_ret > THRESHOLD).astype(int)

    feats = feats.iloc[:-FUTURE_WIN]
    y_raw = y_raw.iloc[:-FUTURE_WIN]

    valid = feats.notna().all(axis=1) & y_raw.notna()
    feats = feats[valid]
    y_raw = y_raw[valid]

    return feats.values.astype(np.float32), y_raw.values.astype(np.float32)


def _construir_y_entrenar(X_train, y_train, X_val, y_val, n_features):
    import tensorflow as tf
    from tensorflow.keras.models import Sequential
    from tensorflow.keras.layers import LSTM, Dense, Dropout
    from tensorflow.keras.callbacks import EarlyStopping
    from sklearn.utils.class_weight import compute_class_weight

    # Corregir bias hacia HOLD: ponderar clases inversamente a su frecuencia
    cw_vals = compute_class_weight("balanced", classes=np.array([0, 1]),
                                   y=y_train.astype(int))
    cw_dict = {0: float(cw_vals[0]), 1: float(cw_vals[1])}
    print(f"  Class weights: DOWN={cw_dict[0]:.3f}  UP={cw_dict[1]:.3f}")

    l2 = tf.keras.regularizers.l2(1e-4)
    model = Sequential([
        LSTM(64, return_sequences=True,
             kernel_regularizer=l2,
             recurrent_regularizer=l2,
             input_shape=(WINDOW_LSTM, n_features)),
        Dropout(0.35),
        LSTM(32,
             kernel_regularizer=l2,
             recurrent_regularizer=l2),
        Dropout(0.35),
        Dense(16, activation="relu", kernel_regularizer=l2),
        Dense(1,  activation="sigmoid"),
    ])
    model.compile(optimizer="adam", loss="binary_crossentropy", metrics=["accuracy"])

    model.fit(
        X_train, y_train,
        validation_data=(X_val, y_val),
        epochs=100,
        batch_size=64,
        class_weight=cw_dict,
        callbacks=[EarlyStopping(monitor="val_loss", patience=15,
                                 restore_best_weights=True, verbose=0)],
        verbose=0,
    )
    return model


def _guardar_version(ruta: str, acc: float, activo: int):
    metricas = {
        "accuracy_test":       round(acc, 4),
        "fecha_entrenamiento": datetime.utcnow().isoformat(),
    }
    with connect() as conn:
        if activo:
            conn.execute(
                "UPDATE model_versions SET activo=0 WHERE agent_name='PredictionAgent'"
            )
        conn.execute(
            "INSERT INTO model_versions "
            "(agent_name, ruta_archivo, fecha_entrenamiento, metricas_json, activo) "
            "VALUES (?, ?, ?, ?, ?)",
            ("PredictionAgent", ruta,
             datetime.utcnow().isoformat(), json.dumps(metricas), activo),
        )


def reentrenar_modelos():
    print(f"\n{'='*55}")
    print(f"REENTRENAMIENTO — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*55}")

    n_trades = _contar_trades_cerrados()
    print(f"Operaciones cerradas en DB: {n_trades}")
    if n_trades < MIN_TRADES:
        print(f"  Insuficientes (mínimo {MIN_TRADES}). Saliendo sin reentrenar.")
        return {
            "status": "skipped",
            "razon": f"Solo {n_trades} operaciones cerradas (mínimo {MIN_TRADES})",
        }

    acc_anterior = _acc_modelo_activo()
    print(f"Accuracy modelo activo: {acc_anterior:.4f}")

    print("Preparando datos de entrenamiento...")
    vals, labels = _preparar_datos_enriquecidos()

    X, y = [], []
    for i in range(WINDOW_LSTM, len(vals)):
        X.append(vals[i - WINDOW_LSTM:i])
        y.append(labels[i])
    X = np.array(X, dtype=np.float32)
    y = np.array(y, dtype=np.float32)

    n       = len(X)
    n_train = int(n * 0.70)
    n_val   = int(n * 0.15)

    X_train, y_train = X[:n_train],              y[:n_train]
    X_val,   y_val   = X[n_train:n_train+n_val], y[n_train:n_train+n_val]
    X_test,  y_test  = X[n_train+n_val:],        y[n_train+n_val:]

    print(f"  Train: {len(X_train)} | Val: {len(X_val)} | Test: {len(X_test)}")
    print("Entrenando nuevo modelo...")

    model = _construir_y_entrenar(X_train, y_train, X_val, y_val, X_train.shape[2])

    _, acc_nueva = model.evaluate(X_test, y_test, verbose=0)
    acc_nueva = float(acc_nueva)
    print(f"Accuracy nuevo modelo:  {acc_nueva:.4f}")

    if acc_nueva >= acc_anterior:
        MODEL_PATH.parent.mkdir(exist_ok=True)
        model.save(str(MODEL_PATH))
        _guardar_version(str(MODEL_PATH), acc_nueva, activo=1)
        print(f"✅ Nuevo modelo guardado como activo (mejora: {acc_nueva - acc_anterior:+.4f})")
        resultado = "mejorado"
    else:
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        fecha_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        ruta_arch = ARCHIVE_DIR / f"lstm_nq_{fecha_str}.keras"
        model.save(str(ruta_arch))
        _guardar_version(str(ruta_arch), acc_nueva, activo=0)
        print(f"⚠️  Modelo archivado (peor que el anterior: {acc_nueva - acc_anterior:+.4f})")
        resultado = "archivado"

    resumen = {
        "status":         "completado",
        "resultado":      resultado,
        "acc_anterior":   round(acc_anterior, 4),
        "acc_nueva":      round(acc_nueva, 4),
        "diferencia":     round(acc_nueva - acc_anterior, 4),
        "timestamp":      datetime.utcnow().isoformat(),
    }
    print(f"\nResumen: {json.dumps(resumen, indent=2)}")
    return resumen


def programar_reentrenamiento():
    print("Scheduler iniciado. Reentrenamiento programado cada domingo a las 02:00 AM.")
    scheduler = BlockingScheduler()
    scheduler.add_job(
        reentrenar_modelos,
        trigger="cron",
        day_of_week="sun",
        hour=2,
        minute=0,
        id="reentrenamiento_semanal",
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("Scheduler detenido.")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--ahora":
        reentrenar_modelos()
    else:
        programar_reentrenamiento()
