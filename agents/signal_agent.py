import sys
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase
from data.db import connect


class SignalAgent(AgentBase):
    def __init__(self):
        super().__init__("SignalAgent")

    def _leer_ultimo_output(self, agent_name: str) -> dict | None:
        with connect() as conn:
            row = conn.execute(
                "SELECT output_json FROM agent_outputs "
                "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                (agent_name,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def analizar(self, df=None):
        tech_out = self._leer_ultimo_output("TechnicalAgent")
        pred_out = self._leer_ultimo_output("PredictionAgent")
        risk_out = self._leer_ultimo_output("RiskAgent")

        if not all([tech_out, pred_out, risk_out]):
            faltantes = [n for n, o in [("TechnicalAgent", tech_out),
                                         ("PredictionAgent", pred_out),
                                         ("RiskAgent", risk_out)] if not o]
            output = {
                "senal": "HOLD",
                "confianza": 0.0,
                "razon_tecnica": None,
                "razon_predictiva": None,
                "riesgo_aprobado": False,
                "explicacion": f"HOLD: Faltan outputs de: {', '.join(faltantes)}.",
            }
            self.guardar_output(output, 0.0)
            return output

        score_tecnico = float(tech_out.get("score", 0.0))
        prob_subida   = float(pred_out.get("probabilidad_subida", 0.5))
        operar        = bool(risk_out.get("operar", False))

        # ── Lógica de combinación v1 ────────────────────────────────────────
        if not operar:
            senal      = "HOLD"
            confianza  = 1.0
            explicacion = (
                f"HOLD: RiskAgent bloqueo la operacion. "
                f"Drawdown del dia: ${risk_out.get('drawdown_hoy', 0):.2f}."
            )
        elif score_tecnico > 0.2 and prob_subida > 0.55:
            senal       = "BUY"
            confianza   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            explicacion = (
                f"BUY: Score tecnico {score_tecnico:+.2f} y "
                f"prob subida {prob_subida:.2%} confirman sesgo alcista."
            )
        elif score_tecnico < -0.2 and prob_subida < 0.45:
            senal       = "SELL"
            confianza   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            explicacion = (
                f"SELL: Score tecnico {score_tecnico:+.2f} y "
                f"prob subida {prob_subida:.2%} confirman sesgo bajista."
            )
        else:
            senal       = "HOLD"
            confianza   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            explicacion = (
                f"HOLD: Senales mixtas. "
                f"Score tecnico {score_tecnico:+.2f}, prob subida {prob_subida:.2%}."
            )

        output = {
            "senal":            senal,
            "confianza":        round(float(confianza), 4),
            "razon_tecnica":    score_tecnico,
            "razon_predictiva": prob_subida,
            "riesgo_aprobado":  operar,
            "explicacion":      explicacion,
        }

        self.guardar_output(output, float(confianza))
        return output
