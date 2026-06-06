import sys
import logging
import numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

logger = logging.getLogger("ATLAS")

import tensorflow as tf
from agents.base import AgentBase
from data.features import calcular_features, WINDOW_LSTM

_MODEL_KERAS = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
_MODEL_H5    = Path(__file__).parent.parent / "models" / "lstm_nq.h5"
MODEL_PATH   = _MODEL_KERAS if _MODEL_KERAS.exists() else _MODEL_H5


class PredictionAgent(AgentBase):
    def __init__(self):
        super().__init__("PredictionAgent")
        self.model = None
        self._online_compilado = False
        self._cargar_modelo()

    def _cargar_modelo(self):
        # Prioriza .keras (nativo Keras 3); cae a .h5 legacy si no existe
        ruta = _MODEL_KERAS if _MODEL_KERAS.exists() else _MODEL_H5
        if not ruta.exists():
            logger.warning("[PredictionAgent] Modelo no encontrado en %s. "
                           "Ejecuta training/train_lstm.py primero.", ruta)
            return
        self.model = tf.keras.models.load_model(str(ruta))
        logger.info("[PredictionAgent] Modelo cargado desde %s", ruta)

    def recargar_modelo(self):
        """Hot-reload del modelo en memoria tras un reentrenamiento."""
        self.model = None
        self._online_compilado = False
        self._cargar_modelo()
        estado = "cargado" if self.model is not None else "no encontrado"
        logger.info(f"[PredictionAgent] Hot-reload: modelo {estado}.")

    def analizar(self, df):
        if self.model is None:
            logger.warning(
                "[PredictionAgent] Modelo LSTM no cargado — "
                "prob_subida fija en 0.5, F2 no aporta señal real."
            )
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada":  "lateral",
                "confianza":           0.0,
                "modelo_activo":       False,
                "explicacion":         "Modelo no cargado. Ejecuta training/train_lstm.py primero.",
            }
            self.guardar_output(output, 0.0)
            return output

        feats = calcular_features(df).dropna()

        if len(feats) < WINDOW_LSTM:
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada": "lateral",
                "confianza": 0.0,
                "explicacion": f"Datos insuficientes ({len(feats)} filas validas, se necesitan {WINDOW_LSTM}).",
            }
            self.guardar_output(output, 0.0)
            return output

        # Ventana de los últimos WINDOW_LSTM períodos
        ventana = feats.values[-WINDOW_LSTM:].astype(np.float32)

        # Validar que el número de features coincide con el modelo (transición segura)
        n_model = self.model.input_shape[-1]
        if n_model != ventana.shape[-1]:
            logger.warning(
                "[PredictionAgent] Feature mismatch: modelo=%d features, actual=%d — "
                "devolviendo neutral hasta reentrenamiento",
                n_model, ventana.shape[-1])
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada":  "lateral",
                "confianza":           0.0,
                "modelo_activo":       False,
                "explicacion":         f"Feature mismatch ({n_model} vs {ventana.shape[-1]}). Requiere reentrenamiento.",
            }
            self.guardar_output(output, 0.0)
            return output

        # Validar NaN antes de predecir (lección OP#14: VWAP=NaN contamina la predicción)
        nan_count = int(np.isnan(ventana).sum())
        if nan_count > 0:
            logger.warning(
                "[PredictionAgent] %d NaN en features de la ventana — "
                "retornando prob_subida=0.5 (neutro). Revisar calcular_features().",
                nan_count)
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada":  "lateral",
                "confianza":           0.0,
                "modelo_activo":       False,
                "explicacion":         f"{nan_count} features con NaN. Prediccion no confiable.",
            }
            self.guardar_output(output, 0.0)
            return output

        X = ventana.reshape(1, WINDOW_LSTM, -1)

        prob = float(self.model.predict(X, verbose=0)[0][0])

        if prob > 0.55:
            direccion = "alcista"
        elif prob < 0.45:
            direccion = "bajista"
        else:
            direccion = "lateral"

        confianza = abs(prob - 0.5) * 2  # escala 0..1

        output = {
            "probabilidad_subida": round(prob, 4),
            "direccion_esperada": direccion,
            "confianza": round(confianza, 4),
            "modelo_activo": True,
            "explicacion": (
                f"LSTM predice direccion {direccion}. "
                f"Prob subida: {prob:.2%}. Confianza: {confianza:.2%}."
            ),
        }

        self.guardar_output(output, confianza)
        return output

    def aprender_online(self, df) -> dict:
        """Un paso de gradiente sobre la última vela 1h confirmada."""
        if self.model is None:
            return {"ok": False, "razon": "modelo no cargado"}
        try:
            feats = calcular_features(df).dropna()
            if len(feats) < WINDOW_LSTM + 2:
                return {"ok": False, "razon": f"insuficientes ({len(feats)})"}

            closes = df.loc[feats.index, "Close"].values
            if len(closes) < WINDOW_LSTM + 2:
                return {"ok": False, "razon": "closes insuficientes"}

            # Ventana: WINDOW_LSTM pasos terminando antes de la vela recién confirmada
            X = feats.values[-(WINDOW_LSTM + 2):-2].astype(np.float32)
            if np.isnan(X).any():
                return {"ok": False, "razon": "NaN en features"}
            if self.model.input_shape[-1] != X.shape[-1]:
                return {"ok": False, "razon": f"feature mismatch ({self.model.input_shape[-1]} vs {X.shape[-1]})"}

            # Etiqueta: ¿subió la última vela 1h confirmada?
            label = float(closes[-2] > closes[-3])
            X = X.reshape(1, WINDOW_LSTM, -1)
            y = np.array([[label]], dtype=np.float32)

            if not self._online_compilado:
                self.model.compile(
                    optimizer=tf.keras.optimizers.Adam(learning_rate=1e-5),
                    loss="binary_crossentropy",
                )
                self._online_compilado = True

            loss = float(self.model.train_on_batch(X, y))
            return {"ok": True, "loss": round(loss, 6), "label": label}
        except Exception as exc:
            logger.warning("[PredictionAgent] aprender_online: %s", exc)
            return {"ok": False, "razon": str(exc)}
