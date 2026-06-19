import logging
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

logger = logging.getLogger("ATLAS")

import tensorflow as tf

from agents.base import AgentBase
from data.features import WINDOW_LSTM, calcular_features

_MODEL_KERAS = Path(__file__).parent.parent / "models" / "lstm_nq.keras"
_MODEL_H5 = Path(__file__).parent.parent / "models" / "lstm_nq.h5"
MODEL_PATH = _MODEL_KERAS if _MODEL_KERAS.exists() else _MODEL_H5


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
            logger.warning(
                "[PredictionAgent] Modelo no encontrado en %s. "
                "Ejecuta training/train_lstm.py primero.",
                ruta,
            )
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
                "direccion_esperada": "lateral",
                "confianza": 0.0,
                "modelo_activo": False,
                "explicacion": "Modelo no cargado. Ejecuta training/train_lstm.py primero.",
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
                n_model,
                ventana.shape[-1],
            )
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada": "lateral",
                "confianza": 0.0,
                "modelo_activo": False,
                "explicacion": f"Feature mismatch ({n_model} vs {ventana.shape[-1]}). Requiere reentrenamiento.",
            }
            self.guardar_output(output, 0.0)
            return output

        # Validar NaN antes de predecir (lección OP#14: VWAP=NaN contamina la predicción)
        nan_count = int(np.isnan(ventana).sum())
        if nan_count > 0:
            logger.warning(
                "[PredictionAgent] %d NaN en features de la ventana — "
                "retornando prob_subida=0.5 (neutro). Revisar calcular_features().",
                nan_count,
            )
            output = {
                "probabilidad_subida": 0.5,
                "direccion_esperada": "lateral",
                "confianza": 0.0,
                "modelo_activo": False,
                "explicacion": f"{nan_count} features con NaN. Prediccion no confiable.",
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

    def _get_closes(self, df, feats):
        """Extrae el array de closes alineado con feats.index (soporta close/Close)."""
        col = "close" if "close" in df.columns else "Close"
        return df[col].reindex(feats.index).values

    def _compilar_online(self):
        if not self._online_compilado:
            self.model.compile(
                optimizer=tf.keras.optimizers.Adam(learning_rate=1e-5),
                loss="binary_crossentropy",
            )
            self._online_compilado = True

    def aprender_online(self, df, n_pasos: int = 12) -> dict:
        """Mini-batch de n_pasos velas 1h: gradientes más estables que 1 muestra."""
        if self.model is None:
            return {"ok": False, "razon": "modelo no cargado"}
        try:
            feats = calcular_features(df).dropna()
            closes = self._get_closes(df, feats)
            needed = WINDOW_LSTM + n_pasos + 1

            if len(feats) < needed or len(closes) < needed:
                return {"ok": False, "razon": f"insuficientes ({len(feats)})"}
            try:
                n_model = self.model.input_shape[-1]
            except Exception:
                try:
                    n_model = self.model.layers[0].output_shape[-1]
                except Exception:
                    n_model = None
            if n_model is not None and n_model != feats.shape[-1]:
                return {"ok": False, "razon": f"feature mismatch ({n_model} vs {feats.shape[-1]})"}

            vals = feats.values
            X_batch, y_batch = [], []
            for offset in range(n_pasos, 0, -1):
                end = len(vals) - offset
                if end < WINDOW_LSTM:
                    continue
                x = vals[end - WINDOW_LSTM : end].astype(np.float32)
                if np.isnan(x).any() or end >= len(closes):
                    continue
                label = float(closes[end] > closes[end - 1])
                X_batch.append(x)
                y_batch.append(label)

            if not X_batch:
                return {"ok": False, "razon": "sin muestras válidas"}

            X = np.array(X_batch, dtype=np.float32)
            y = np.array(y_batch, dtype=np.float32)

            self._compilar_online()
            raw = self.model.train_on_batch(X, y)
            loss = float(raw[0] if isinstance(raw, (list, tuple, np.ndarray)) else raw)
            return {
                "ok": True,
                "loss": round(loss, 6),
                "n_muestras": len(X_batch),
                "label": y_batch[-1],
            }
        except Exception as exc:
            logger.warning("[PredictionAgent] aprender_online: %s", exc)
            return {"ok": False, "razon": str(exc)}

    def aprender_de_trade(self, df, label_subida: bool, n_refuerzo: int = 3) -> dict:
        """Refuerzo dirigido: el resultado real del trade retroalimenta al modelo.

        label_subida=True  → precio subió (BUY ganó / SELL perdió)
        label_subida=False → precio bajó (SELL ganó / BUY perdió)
        """
        if self.model is None:
            return {"ok": False, "razon": "modelo no cargado"}
        try:
            feats = calcular_features(df).dropna()
            if len(feats) < WINDOW_LSTM + 1:
                return {"ok": False, "razon": f"insuficientes ({len(feats)})"}

            x = feats.values[-WINDOW_LSTM - 1 : -1].astype(np.float32)
            if np.isnan(x).any():
                return {"ok": False, "razon": "NaN en features"}
            try:
                n_model = self.model.input_shape[-1]
            except Exception:
                try:
                    n_model = self.model.layers[0].output_shape[-1]
                except Exception:
                    n_model = None
            if n_model is not None and n_model != x.shape[-1]:
                return {"ok": False, "razon": f"feature mismatch ({n_model} vs {x.shape[-1]})"}

            X = x.reshape(1, WINDOW_LSTM, -1)
            y = np.array([float(label_subida)], dtype=np.float32)

            self._compilar_online()
            acum = 0.0
            for _ in range(n_refuerzo):
                raw = self.model.train_on_batch(X, y)
                acum += float(raw[0] if isinstance(raw, (list, tuple, np.ndarray)) else raw)
            return {
                "ok": True,
                "loss": round(acum / n_refuerzo, 6),
                "label_subida": label_subida,
                "n_refuerzo": n_refuerzo,
            }
        except Exception as exc:
            logger.warning("[PredictionAgent] aprender_de_trade: %s", exc)
            return {"ok": False, "razon": str(exc)}
