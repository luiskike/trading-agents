import sys
import logging
import numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

logger = logging.getLogger("ATLAS")

import tensorflow as tf
from agents.base import AgentBase
from data.features import calcular_features, WINDOW_LSTM

MODEL_PATH = Path(__file__).parent.parent / "models" / "lstm_nq.h5"


class PredictionAgent(AgentBase):
    def __init__(self):
        super().__init__("PredictionAgent")
        self.model = None
        self._cargar_modelo()

    def _cargar_modelo(self):
        if not MODEL_PATH.exists():
            print(f"[PredictionAgent] Modelo no encontrado en {MODEL_PATH}. "
                  "Ejecuta training/train_lstm.py primero.")
            return
        self.model = tf.keras.models.load_model(str(MODEL_PATH))
        print(f"[PredictionAgent] Modelo cargado desde {MODEL_PATH}")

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
            "explicacion": (
                f"LSTM predice direccion {direccion}. "
                f"Prob subida: {prob:.2%}. Confianza: {confianza:.2%}."
            ),
        }

        self.guardar_output(output, confianza)
        return output
