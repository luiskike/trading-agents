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
