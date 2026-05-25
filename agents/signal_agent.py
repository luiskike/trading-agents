import sys
import json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase
from data.db import connect

TOURNAMENT_PATH = Path(__file__).parent.parent / "storage" / "strategy_tournament.json"


def _load_strategies():
    from agents.strategies.orb_strategy           import ORBStrategy
    from agents.strategies.vwap_strategy          import VWAPStrategy
    from agents.strategies.ema_trend_strategy     import EMATrendStrategy
    from agents.strategies.supply_demand_strategy import SupplyDemandStrategy
    from agents.strategies.first_pullback_strategy import FirstPullbackStrategy
    return [
        ORBStrategy(),
        VWAPStrategy(),
        EMATrendStrategy(),
        SupplyDemandStrategy(),
        FirstPullbackStrategy(),
    ]


def _load_weights() -> tuple[dict, str | None]:
    """Load profit factors and winner from tournament JSON. Returns (weights, winner_name)."""
    if not TOURNAMENT_PATH.exists():
        return {}, None
    try:
        data = json.loads(TOURNAMENT_PATH.read_text())
    except Exception:
        return {}, None

    weights = {}
    winner  = data.get('ganadora')
    for s in data.get('strategies', []):
        pf = s.get('profit_factor')
        if pf is None or pf == 0:
            pf = 1.0
        pf = min(float(pf), 10.0)   # cap to avoid 9999 values
        weights[s['strategy']] = pf
    return weights, winner


class SignalAgent(AgentBase):
    def __init__(self):
        super().__init__("SignalAgent")
        self._strategies = _load_strategies()
        self._weights, self._winner = _load_weights()

    def _leer_ultimo_output(self, agent_name: str) -> dict | None:
        with connect() as conn:
            row = conn.execute(
                "SELECT output_json FROM agent_outputs "
                "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                (agent_name,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    # ── Estrategia votes ──────────────────────────────────────────────────────

    def _run_strategies(self, df) -> tuple[str, float, dict]:
        """Run all strategies, weighted vote. Returns (signal, score, votes_dict)."""
        votes        = {}
        weight_buy   = 0.0
        weight_sell  = 0.0
        total_weight = 0.0

        for strategy in self._strategies:
            try:
                sig = strategy.generate_signal(df)
            except Exception as exc:
                sig = {'signal': 'HOLD', 'confidence': 0.0,
                       'reason': f"Error: {exc}"}

            w = self._weights.get(strategy.name, 1.0)
            # La estrategia ganadora tiene doble peso
            if strategy.name == self._winner:
                w *= 2.0

            votes[strategy.name] = {
                'signal':     sig.get('signal', 'HOLD'),
                'confidence': round(float(sig.get('confidence', 0.0)), 4),
                'weight':     round(w, 4),
                'reason':     sig.get('reason', ''),
            }

            total_weight += w
            if sig.get('signal') == 'BUY':
                weight_buy  += w
            elif sig.get('signal') == 'SELL':
                weight_sell += w

        if total_weight == 0:
            return 'HOLD', 0.0, votes

        score_buy  = weight_buy  / total_weight
        score_sell = weight_sell / total_weight

        if score_buy >= 0.6:
            return 'HOLD' if score_buy < 0.6 else 'BUY',  score_buy,  votes
        if score_sell >= 0.6:
            return 'SELL', score_sell, votes
        return 'HOLD', max(score_buy, score_sell), votes

    # ── analizar ─────────────────────────────────────────────────────────────

    def analizar(self, df=None):
        tech_out = self._leer_ultimo_output("TechnicalAgent")
        pred_out = self._leer_ultimo_output("PredictionAgent")
        risk_out = self._leer_ultimo_output("RiskAgent")

        if not all([tech_out, pred_out, risk_out]):
            faltantes = [n for n, o in [("TechnicalAgent", tech_out),
                                         ("PredictionAgent", pred_out),
                                         ("RiskAgent", risk_out)] if not o]
            output = {
                "senal": "HOLD", "confianza": 0.0,
                "razon_tecnica": None, "razon_predictiva": None,
                "riesgo_aprobado": False,
                "explicacion": f"HOLD: Faltan outputs de: {', '.join(faltantes)}.",
                "votos": {}, "estrategia_lider": None, "consenso": 0,
            }
            self.guardar_output(output, 0.0)
            return output

        score_tecnico = float(tech_out.get("score", 0.0))
        prob_subida   = float(pred_out.get("probabilidad_subida", 0.5))
        operar        = bool(risk_out.get("operar", False))

        # ── Lógica clásica de agentes ─────────────────────────────────────
        if not operar:
            senal_base  = "HOLD"
            conf_base   = 1.0
            expl_base   = (f"HOLD: RiskAgent bloqueó. "
                           f"Drawdown: ${risk_out.get('drawdown_hoy', 0):.2f}.")
        elif score_tecnico > 0.2 and prob_subida > 0.55:
            senal_base  = "BUY"
            conf_base   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            expl_base   = (f"Score técnico {score_tecnico:+.2f} + "
                           f"prob subida {prob_subida:.2%}.")
        elif score_tecnico < -0.2 and prob_subida < 0.45:
            senal_base  = "SELL"
            conf_base   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            expl_base   = (f"Score técnico {score_tecnico:+.2f} + "
                           f"prob subida {prob_subida:.2%}.")
        else:
            senal_base  = "HOLD"
            conf_base   = (abs(score_tecnico) + abs(prob_subida - 0.5) * 2) / 2
            expl_base   = (f"Señales mixtas. Score {score_tecnico:+.2f}, "
                           f"prob {prob_subida:.2%}.")

        # ── Votos de estrategias (si hay df disponible) ───────────────────
        votos          = {}
        senal_est      = None
        score_est      = 0.0
        estrategia_lider = None
        consenso       = 0

        if df is not None and len(df) >= 50:
            try:
                senal_est, score_est, votos = self._run_strategies(df)
                # Contar consenso (cuántas estrategias coinciden con la señal final)
                consenso = sum(
                    1 for v in votos.values() if v['signal'] == senal_est
                )
                # Estrategia con mayor influencia (peso * confianza)
                if votos:
                    estrategia_lider = max(
                        votos.items(),
                        key=lambda kv: kv[1]['weight'] * kv[1]['confidence']
                    )[0]
            except Exception as exc:
                votos = {'error': str(exc)}

        # ── Señal final: combinar agentes + estrategias ───────────────────
        if not operar:
            senal_final = "HOLD"
            confianza   = 1.0
            explicacion = expl_base
        elif senal_est and senal_est != "HOLD" and senal_est == senal_base:
            # Consenso entre agentes clásicos y estrategias: refuerzo
            senal_final = senal_base
            confianza   = min(1.0, conf_base * 1.2 + score_est * 0.2)
            explicacion = (f"{senal_base} confirmado por agentes Y estrategias. "
                           f"{expl_base} Líder: {estrategia_lider}.")
        elif senal_est and senal_est != "HOLD" and senal_base == "HOLD":
            # Solo estrategias dan señal
            senal_final = senal_est
            confianza   = score_est
            explicacion = (f"{senal_est} por estrategias (score {score_est:.2f}). "
                           f"Líder: {estrategia_lider}.")
        else:
            senal_final = senal_base
            confianza   = conf_base
            explicacion = expl_base

        output = {
            "senal":             senal_final,
            "confianza":         round(float(confianza), 4),
            "razon_tecnica":     score_tecnico,
            "razon_predictiva":  prob_subida,
            "riesgo_aprobado":   operar,
            "explicacion":       explicacion,
            "votos":             votos,
            "estrategia_lider":  estrategia_lider,
            "consenso":          consenso,
        }

        self.guardar_output(output, float(confianza))
        return output
