# LECCIONES OPERACIONALES — Semana 1
# 1. No entrar SELL con score_tecnico > 0.3 (implementado)
# 2. Cerrar si señal contraria 3 ciclos (implementado)
# 3. Trailing stop desde ganancia 100pts (implementado)
# 4. Revisar ATR despues de 20 operaciones (pendiente)

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.base import AgentBase
from data.db import connect

logger = logging.getLogger("ATLAS")

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
TOURNAMENT_PATH = Path(__file__).parent.parent / "storage" / "strategy_tournament.json"


def _leer_umbral() -> float:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text())
        return float(cfg.get("sistema", {}).get("confianza_minima", 0.55))
    except Exception:
        return 0.55


def _load_strategies():
    # EMA (PF=0.92) y FirstPullback (PF=0.80) desactivados — profit factor < 1.0
    from agents.strategies.orb_strategy import ORBStrategy
    from agents.strategies.supply_demand_strategy import SupplyDemandStrategy
    from agents.strategies.vwap_strategy import VWAPStrategy

    return [
        ORBStrategy(),
        VWAPStrategy(),
        SupplyDemandStrategy(),
    ]


def _load_base_weights() -> tuple[dict, str | None]:
    """Carga profit factors y ganadora del torneo. Retorna (weights, winner_name)."""
    if not TOURNAMENT_PATH.exists():
        return {}, None
    try:
        data = json.loads(TOURNAMENT_PATH.read_text())
    except Exception:
        return {}, None

    weights = {}
    winner = data.get("ganadora")
    for s in data.get("strategies", []):
        pf = s.get("profit_factor")
        if pf is None or pf == 0:
            pf = 1.0
        pf = min(float(pf), 10.0)
        weights[s["strategy"]] = pf
    return weights, winner


class SignalAgent(AgentBase):
    def __init__(self):
        super().__init__("SignalAgent")
        self._strategies = _load_strategies()
        self._base_weights, self._winner = _load_base_weights()

        # Nuevos agentes de contexto
        from agents.macro_agent import MacroAgent
        from agents.regime_agent import RegimeAgent
        from agents.session_agent import SessionAgent

        self._regime_agent = RegimeAgent()
        self._session_agent = SessionAgent()
        self._macro_agent = MacroAgent()
        from agents.tendencia_agent import TendenciaAgent

        self._tendencia_agent = TendenciaAgent()
        from agents.correlacion_agent import CorrelacionAgent

        self._correlacion_agent = CorrelacionAgent()
        from agents.volumen_agent import VolumenAgent

        self._volumen_agent = VolumenAgent()
        from agents.day_type_agent import DayTypeAgent

        self._day_type_agent = DayTypeAgent()

    # ── Leer último output de un agente desde DB ──────────────────────────────

    def _leer_ultimo_output(self, agent_name: str) -> dict | None:
        with connect() as conn:
            row = conn.execute(
                "SELECT output_json FROM agent_outputs "
                "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                (agent_name,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    # ── Construir pesos dinámicos ─────────────────────────────────────────────

    def _build_dynamic_weights(self, regime_out: dict, session_out: dict) -> dict:
        """Retorna pesos del backtesting (profit factors) sin multiplicadores dinámicos.

        Los multiplicadores acumulativos (winner×régimen×sesión) distorsionaban los pesos:
        VWAP llegaba a 11.43 cuando el correcto según backtesting es 2.54.
        """
        return dict(self._base_weights)

    # ── Votación de estrategias ───────────────────────────────────────────────

    def _run_strategies(self, df, dynamic_weights: dict) -> tuple[str, float, dict]:
        votes = {}
        weight_buy = 0.0
        weight_sell = 0.0
        total_weight = 0.0

        for strategy in self._strategies:
            try:
                sig = strategy.generate_signal(df)
            except Exception as exc:
                sig = {"signal": "HOLD", "confidence": 0.0, "reason": f"Error: {exc}"}

            w = dynamic_weights.get(strategy.name, 1.0)

            votes[strategy.name] = {
                "signal": sig.get("signal", "HOLD"),
                "confidence": round(float(sig.get("confidence", 0.0)), 4),
                "weight": round(w, 4),
                "reason": sig.get("reason", ""),
            }

            total_weight += w
            if sig.get("signal") == "BUY":
                weight_buy += w
            elif sig.get("signal") == "SELL":
                weight_sell += w

        if total_weight == 0:
            return "HOLD", 0.0, votes

        score_buy = weight_buy / total_weight
        score_sell = weight_sell / total_weight

        if score_buy >= 0.6:
            return "BUY", score_buy, votes
        if score_sell >= 0.6:
            return "SELL", score_sell, votes
        return "HOLD", max(score_buy, score_sell), votes

    # ── analizar ─────────────────────────────────────────────────────────────

    def analizar(self, df=None):
        # ── Modo de operación activo ──────────────────────────────────────────
        try:
            import yaml as _yaml

            _cfg = _yaml.safe_load(_CFG_PATH.read_text())
            modo_actual = _cfg.get("sistema", {}).get("modo_actual", "aprendizaje")
        except Exception:
            modo_actual = "aprendizaje"

        if modo_actual in ("transicion", "real"):
            try:
                from core.obsidian_consultor import ObsidianConsultor

                ctx_modo = ObsidianConsultor().contexto_modo(modo_actual)
                restricciones = ctx_modo.get("restricciones", [])
                if restricciones:
                    logger.info(
                        "[SignalAgent] Modo %s — restricciones: %s",
                        modo_actual,
                        " | ".join(restricciones),
                    )
            except Exception as exc:
                logger.debug("contexto_modo signal_agent: %s", exc)

        # ── Contexto de mercado ───────────────────────────────────────────────
        try:
            regime_out = self._regime_agent.analizar(df) if df is not None else {}
        except Exception as exc:
            regime_out = {
                "regimen": "RANGO_LATERAL",
                "confianza": 0.0,
                "estrategias_favorecidas": [],
                "estrategias_desfavorecidas": [],
                "ajuste_tamanio": 1.0,
                "explicacion": f"Error: {exc}",
            }

        try:
            session_out = self._session_agent.analizar(df)
        except Exception as exc:
            session_out = {
                "momento": "DESCONOCIDO",
                "operar": True,
                "multiplicador_peso": 1.0,
                "advertencia": None,
                "explicacion": f"Error: {exc}",
            }

        try:
            macro_out = self._macro_agent.analizar(df)
        except Exception as exc:
            macro_out = {
                "operar": True,
                "razon": "",
                "proximo_evento": None,
                "eventos_semana": [],
                "explicacion": f"Error MacroAgent: {exc}",
            }

        # ── PASO 0 — Vetos absolutos ──────────────────────────────────────────
        momento = session_out.get("momento", "")
        if not macro_out.get("operar", True):
            output = {
                "senal": "HOLD",
                "confianza": 0.0,
                "f1": None,
                "f2": None,
                "f3": None,
                "razon_tecnica": None,
                "razon_predictiva": None,
                "riesgo_aprobado": False,
                "explicacion": f"HOLD: MacroAgent bloqueó. {macro_out.get('razon', '')}",
                "votos": {},
                "estrategia_lider": None,
                "consenso": 0,
                "regimen_actual": regime_out.get("regimen"),
                "momento_sesion": momento,
                "eventos_macro": macro_out.get("proximo_semana"),
                "pesos_usados": {},
                "razon_completa": macro_out.get("explicacion", ""),
                "ajuste_tamanio": regime_out.get("ajuste_tamanio", 1.0),
                "desglose_confianza": {},
            }
            self.guardar_output(output, 0.0)
            return output

        if momento in ("MEDIODIA", "CIERRE", "FUERA_HORARIO", "FIN_SEMANA") and not session_out.get(
            "operar", False
        ):
            adv = session_out.get("advertencia") or f"No operar en {momento}"
            output = {
                "senal": "HOLD",
                "confianza": 0.0,
                "f1": None,
                "f2": None,
                "f3": None,
                "razon_tecnica": None,
                "razon_predictiva": None,
                "riesgo_aprobado": False,
                "explicacion": f"HOLD: SessionAgent bloqueó ({momento}). {adv}",
                "votos": {},
                "estrategia_lider": None,
                "consenso": 0,
                "regimen_actual": regime_out.get("regimen"),
                "momento_sesion": momento,
                "eventos_macro": macro_out.get("proximo_semana"),
                "pesos_usados": {},
                "razon_completa": session_out.get("explicacion", ""),
                "ajuste_tamanio": regime_out.get("ajuste_tamanio", 1.0),
                "desglose_confianza": {},
            }
            self.guardar_output(output, 0.0)
            return output

        # ── Leer outputs de agentes clásicos ─────────────────────────────────
        tech_out = self._leer_ultimo_output("TechnicalAgent")
        pred_out = self._leer_ultimo_output("PredictionAgent")
        risk_out = self._leer_ultimo_output("RiskAgent")

        if not all([tech_out, pred_out, risk_out]):
            faltantes = [
                n
                for n, o in [
                    ("TechnicalAgent", tech_out),
                    ("PredictionAgent", pred_out),
                    ("RiskAgent", risk_out),
                ]
                if not o
            ]
            output = {
                "senal": "HOLD",
                "confianza": 0.0,
                "f1": None,
                "f2": None,
                "f3": None,
                "razon_tecnica": None,
                "razon_predictiva": None,
                "riesgo_aprobado": False,
                "explicacion": f"HOLD: Faltan outputs de: {', '.join(faltantes)}.",
                "votos": {},
                "estrategia_lider": None,
                "consenso": 0,
                "regimen_actual": regime_out.get("regimen"),
                "momento_sesion": momento,
                "eventos_macro": macro_out.get("proximo_semana"),
                "pesos_usados": {},
                "razon_completa": "",
                "ajuste_tamanio": regime_out.get("ajuste_tamanio", 1.0),
                "desglose_confianza": {},
            }
            self.guardar_output(output, 0.0)
            return output

        score_tecnico = float(tech_out.get("score", 0.0))
        prob_subida = float(pred_out.get("probabilidad_subida", 0.5))
        operar = bool(risk_out.get("operar", False))

        # ── Veto de riesgo ────────────────────────────────────────────────────
        if not operar:
            output = {
                "senal": "HOLD",
                "confianza": 0.0,
                "f1": None,
                "f2": None,
                "f3": None,
                "razon_tecnica": score_tecnico,
                "razon_predictiva": prob_subida,
                "riesgo_aprobado": False,
                "explicacion": (
                    f"HOLD: RiskAgent bloqueó. Drawdown: ${risk_out.get('drawdown_hoy', 0):.2f}."
                ),
                "votos": {},
                "estrategia_lider": None,
                "consenso": 0,
                "regimen_actual": regime_out.get("regimen"),
                "momento_sesion": momento,
                "eventos_macro": macro_out.get("proximo_semana"),
                "pesos_usados": {},
                "razon_completa": "",
                "ajuste_tamanio": regime_out.get("ajuste_tamanio", 1.0),
                "desglose_confianza": {},
            }
            self.guardar_output(output, 0.0)
            return output

        # ── Tendencia multi-timeframe ─────────────────────────────────────────
        try:
            tendencia_out = self._tendencia_agent.analizar()
        except Exception as exc:
            tendencia_out = {
                "tendencia_1m": "NEUTRAL",
                "tendencia_15m": "NEUTRAL",
                "tendencia_1h": "NEUTRAL",
                "consenso": "NEUTRAL",
                "fuerza": 0.0,
            }
            logger.debug("TendenciaAgent signal_agent: %s", exc)

        # ── Correlación macro (SP500 / DXY / TNX) ────────────────────────────
        try:
            correlacion_out = self._correlacion_agent.analizar()
        except Exception as exc:
            correlacion_out = dict(
                {
                    "sp500_cambio": 0.0,
                    "dxy_cambio": 0.0,
                    "tnx_cambio": 0.0,
                    "presion_bajista": 0,
                    "alerta_macro": False,
                    "resumen": "",
                }
            )
            logger.debug("CorrelacionAgent signal_agent: %s", exc)

        # ── Volumen ───────────────────────────────────────────────────────────
        try:
            volumen_out = self._volumen_agent.analizar()
        except Exception as exc:
            volumen_out = {
                "volumen_relativo": 1.0,
                "confirmacion": "NEUTRAL",
                "no_comprar": False,
                "no_vender": False,
                "movimiento_sospechoso": False,
            }
            logger.debug("VolumenAgent signal_agent: %s", exc)

        # ── Tipo de día ───────────────────────────────────────────────────────
        try:
            day_type_out = self._day_type_agent.analizar()
        except Exception as exc:
            day_type_out = {"day_type": "LATERAL", "score": 0, "razon": ""}
            logger.debug("DayTypeAgent signal_agent: %s", exc)

        # ── Pesos dinámicos + votación de estrategias ─────────────────────────
        votos = {}
        senal_est = None
        estrategia_lider = None
        dynamic_weights = {}

        if df is not None and len(df) >= 50:
            dynamic_weights = self._build_dynamic_weights(regime_out, session_out)
            try:
                senal_est, _score_est, votos = self._run_strategies(df, dynamic_weights)
            except Exception:
                votos = {}

        # ── Dirección candidata ───────────────────────────────────────────────
        # Prioridad 1: tech y pred coinciden.
        # Prioridad 2: al menos una estrategia rentable (peso > 1.0) vota BUY/SELL.
        #   Peso > 1.0 ≡ profit_factor > 1 en backtesting → señal históricamente válida.
        #   Si varias estrategias rentables votan en distinta dirección, gana la de mayor peso.

        # En días BAJISTA con técnico negativo, el LSTM (12 muestras) tiende a
        # sobrestimar prob alcista y bloquea el path SELL. Usar prob efectiva solo
        # para la elección de candidato (F2 sigue usando prob_subida real).
        _day_type_early = day_type_out.get("day_type", "LATERAL")
        _prob_efectiva = prob_subida
        if _day_type_early == "BAJISTA" and score_tecnico < -0.3:
            _prob_efectiva = min(prob_subida, 0.5)

        if score_tecnico > 0 and _prob_efectiva >= 0.5:
            candidato = "BUY"
        elif score_tecnico < 0 and _prob_efectiva <= 0.5:
            candidato = "SELL"
        else:
            votos_rentables = [
                (v["signal"], v.get("weight", 0))
                for v in votos.values()
                if v.get("weight", 0) > 1.0 and v.get("signal") in ("BUY", "SELL")
            ]
            if votos_rentables:
                candidato = max(votos_rentables, key=lambda x: x[1])[0]
            else:
                candidato = "HOLD"

        # Estrategia líder: solo una que haya votado la dirección del candidato
        # con confianza > 0. El max(weight×confidence) sobre todos los votos
        # producía etiquetas espurias cuando todas votaban HOLD con conf 0
        # (ops nocturnas atribuidas a "ORB") y contaminaba el aprendizaje por
        # estrategia: Obsidian, cooldowns y stats culpaban a quien no operó.
        if candidato in ("BUY", "SELL"):
            afines = {
                k: v
                for k, v in votos.items()
                if v.get("signal") == candidato and v.get("confidence", 0) > 0
            }
            if afines:
                estrategia_lider = max(
                    afines.items(), key=lambda kv: kv[1]["weight"] * kv[1]["confidence"]
                )[0]
            else:
                estrategia_lider = None
        else:
            estrategia_lider = None

        # Candidato original y motivo de bloqueo — se registran como señal
        # contrafactual (etiquetada después con el precio 15/30/60 min) para
        # que el meta-modelo aprenda también de las señales NO operadas.
        candidato_original = candidato
        bloqueado_por = None

        # ── Filtro: régimen con expectativa negativa demostrada ──────────────
        # Backtest 2019-2026: TENDENCIA_ALCISTA_FUERTE = 119 ops (todas BUY),
        # -$6,699 — comprar con la tendencia ya sobreextendida pierde. Operar
        # a mitad de tamaño (ajuste 0.5) en un régimen de expectativa negativa
        # sigue siendo negativo: se bloquea la entrada. La señal queda como
        # contrafactual (bloqueado_por=regimen_negativo), así el aprendizaje
        # sobre este régimen continúa sin pagar por él.
        _regimen_actual = regime_out.get("regimen", "RANGO_LATERAL")
        if candidato in ("BUY", "SELL") and _regimen_actual == "TENDENCIA_ALCISTA_FUERTE":
            candidato = "HOLD"
            bloqueado_por = "regimen_negativo"
            logger.info(
                "Filtro régimen: %s en TENDENCIA_ALCISTA_FUERTE bloqueado "
                "(expectativa negativa en backtest 2019-2026)",
                candidato_original,
            )

        # ── Filtro: estrategia rentable vota fuerte en contra del candidato ───
        # La Prioridad 1 (tech+pred coinciden) puede generar un candidato
        # opuesto al voto de una estrategia con peso > 1.0 (rentable en
        # backtesting) y alta confianza — caso trade #34: candidato SELL vía
        # tech+pred mientras S&D votaba BUY con confianza 0.65. En ese caso
        # preferimos no operar antes que ir contra una señal rentable fuerte.
        if candidato in ("BUY", "SELL"):
            opuesto = "SELL" if candidato == "BUY" else "BUY"
            contras_fuertes = [
                k
                for k, v in votos.items()
                if v.get("weight", 0) > 1.0
                and v.get("signal") == opuesto
                and v.get("confidence", 0) >= 0.6
            ]
            if contras_fuertes:
                logger.info(
                    "Filtro candidato: %s vota(n) %s rentable y fuerte (>=0.6) "
                    "contra candidato %s — HOLD",
                    contras_fuertes,
                    opuesto,
                    candidato,
                )
                candidato = "HOLD"
                bloqueado_por = "voto_contrario_fuerte"

        # ── Filtro de dirección: score técnico contradice la señal ────────────
        razon_filtro_dir = None
        if candidato == "SELL" and score_tecnico > 0.3:
            candidato = "HOLD"
            razon_filtro_dir = "Score técnico alcista contradice SELL"
            bloqueado_por = "score_contradice"
        elif candidato == "BUY" and score_tecnico < -0.3:
            candidato = "HOLD"
            razon_filtro_dir = "Score técnico bajista contradice BUY"
            bloqueado_por = "score_contradice"
        if razon_filtro_dir:
            logger.info(f"Filtro dirección: {razon_filtro_dir} (score={score_tecnico:+.3f})")

        # ── 5 factores de confianza ───────────────────────────────────────────

        # F1 — TechnicalAgent (30%)
        f1 = (score_tecnico + 1.0) / 2.0 * 0.30

        # F2 — PredictionAgent (20%): subido ahora que el modelo tiene 10 features + datos CME
        f2 = prob_subida * 0.20

        # F3 — Consenso de estrategias (25%): solo cuenta votos BUY o SELL.
        # HOLD consensus no aporta confianza direccional.
        votos_validos = [v for v in votos.values() if "error" not in v]
        if votos_validos and candidato in ("BUY", "SELL"):
            votos_favor = sum(1 for v in votos_validos if v.get("signal") == candidato)
            f3 = (votos_favor / len(votos_validos)) * 0.25
        else:
            f3 = 0.0

        # F4 — Régimen favorable (15%)
        regimen = regime_out.get("regimen", "RANGO_LATERAL")
        favorecidas = regime_out.get("estrategias_favorecidas", [])
        desfavorecidas = regime_out.get("estrategias_desfavorecidas", [])
        if regimen == "ALTA_VOLATILIDAD":
            f4 = 0.0  # volatilidad extrema: sin ventaja de régimen
        elif estrategia_lider and estrategia_lider in favorecidas:
            f4 = 0.15  # estrategia favorecida para este régimen
        elif estrategia_lider and estrategia_lider in desfavorecidas:
            f4 = 0.05  # penalizado pero no cero (desfavorable ≠ imposible)
        else:
            f4 = 0.075  # neutral o sin estrategia líder clara

        # F5 — Sesión favorable (10%)
        if momento == "MEDIA_MANANA":
            f5 = 0.10
        elif momento == "APERTURA":
            f5 = 0.05
        else:
            f5 = 0.0

        confianza = min(1.0, f1 + f2 + f3 + f4 + f5)

        votos_debug = [(v.get("signal"), round(v.get("confidence", 0), 2)) for v in votos_validos]
        logger.info(
            f"DEBUG candidato={candidato} score={score_tecnico:+.3f} prob={prob_subida:.3f} "
            f"senal_est={senal_est} votos={votos_debug} "
            f"F1={f1:.3f} F2={f2:.3f} F3={f3:.3f} F4={f4:.3f} F5={f5:.3f} total={confianza:.3f}"
        )

        # ── Señal final (umbral desde config.yaml:sistema:confianza_minima) ────
        umbral_minimo = _leer_umbral()

        # ── Bloqueo por evento crítico (NFP/CPI/FOMC) ────────────────────────
        if macro_out.get("evento_critico") and candidato in ("BUY", "SELL"):
            mins = macro_out.get("minutos_para_evento") or 0
            ev_nombre = macro_out.get("nombre_critico", "evento crítico")
            if mins > 0 and mins <= 30:
                candidato = "HOLD"
                bloqueado_por = "evento_macro"
                logger.info(
                    "MacroAgent: %s en %d min — entrada bloqueada (<30 min)", ev_nombre, mins
                )
            elif mins > 30 and mins <= 120:
                umbral_minimo = min(0.95, umbral_minimo * 1.4)
                logger.info(
                    "MacroAgent: %s en %d min — umbral endurecido → %.2f",
                    ev_nombre,
                    mins,
                    umbral_minimo,
                )
            elif mins <= 0:
                # post-evento: mantener bloqueo 30 min
                candidato = "HOLD"
                bloqueado_por = "evento_macro"
                logger.info(
                    "MacroAgent: %s ocurrió hace %d min — entrada bloqueada (post-evento)",
                    ev_nombre,
                    abs(mins),
                )

        # Ajuste Obsidian: histórico del patrón dirección/régimen
        if candidato in ("BUY", "SELL"):
            try:
                from core.obsidian_consultor import ObsidianConsultor

                patron = ObsidianConsultor().patron_similar(candidato, regimen, datetime.now().hour)
                if patron["total_ops"] >= 3:
                    if patron["win_rate"] < 0.30:
                        umbral_minimo = min(0.95, umbral_minimo * 1.2)
                        logger.info(
                            "Obsidian: patron %s/%s win_rate %.0f%% en %d ops "
                            "→ umbral +20%% (%.2f)",
                            candidato,
                            regimen,
                            patron["win_rate"] * 100,
                            patron["total_ops"],
                            umbral_minimo,
                        )
                    elif patron["win_rate"] > 0.60:
                        umbral_minimo = max(0.10, umbral_minimo * 0.9)
                        logger.info(
                            "Obsidian: patron favorable %s/%s %.0f%% → umbral -10%% (%.2f)",
                            candidato,
                            regimen,
                            patron["win_rate"] * 100,
                            umbral_minimo,
                        )
            except Exception as exc:
                logger.debug("ObsidianConsultor signal_agent: %s", exc)

        # Bloqueo Obsidian: estrategia líder históricamente adversa en este
        # régimen — el MISMO criterio con el que Auto-ObsidianContexto cierra
        # posiciones abiertas. Endurecer el umbral ×1.3 no bastaba: producía
        # churn de abrir→cerrar→reabrir (7 entradas en 3h la noche del
        # 2026-06-11). Si el contexto justifica cerrar, también justifica
        # no abrir.
        if candidato in ("BUY", "SELL") and estrategia_lider:
            try:
                from core.obsidian_consultor import ObsidianConsultor

                ctx_regimen = ObsidianConsultor().contexto_regimen(regimen)
                if estrategia_lider.upper() in [s.upper() for s in ctx_regimen.get("fallan", [])]:
                    candidato = "HOLD"
                    bloqueado_por = "obsidian_regimen"
                    logger.info(
                        "Obsidian: estrategia líder %s falla en régimen %s "
                        "— entrada bloqueada (mismo criterio que "
                        "Auto-ObsidianContexto)",
                        estrategia_lider,
                        regimen,
                    )
            except Exception as exc:
                logger.debug("ObsidianConsultor contexto_regimen signal_agent: %s", exc)

        # Ajuste Obsidian: profit factor de la estrategia líder (Wiki/estrategias-atlas.md).
        # Mismo patrón que el ajuste por régimen de arriba — si el backtesting
        # documentado para esta estrategia tiene PF < 1.0 (perdedora a largo
        # plazo), endurecer el umbral en vez de ignorar ese dato.
        if candidato in ("BUY", "SELL") and estrategia_lider:
            try:
                from core.obsidian_consultor import ObsidianConsultor

                leccion = ObsidianConsultor().leccion_estrategia(estrategia_lider)
                pf = leccion.get("profit_factor")
                if pf is not None and pf < 1.0:
                    umbral_minimo = min(0.95, umbral_minimo * 1.3)
                    logger.info(
                        "Obsidian: estrategia líder %s con PF %.2f < 1.0 → umbral +30%% (%.2f)",
                        estrategia_lider,
                        pf,
                        umbral_minimo,
                    )
            except Exception as exc:
                logger.debug("ObsidianConsultor leccion_estrategia signal_agent: %s", exc)

        # ── Filtro de tendencia multi-timeframe ──────────────────────────────
        if candidato in ("BUY", "SELL"):
            _cons = tendencia_out.get("consenso", "NEUTRAL")
            _fuerza = float(tendencia_out.get("fuerza", 0.0))
            _t1h = tendencia_out.get("tendencia_1h", "NEUTRAL")
            if candidato == "BUY" and _cons == "BAJISTA":
                if _fuerza > 0.7:
                    candidato = "HOLD"
                    bloqueado_por = "tendencia_fuerte"
                    logger.info("TendenciaAgent: bajista fuerte (%.1f) — BUY bloqueado", _fuerza)
                elif _fuerza > 0.5:
                    umbral_minimo = min(0.95, umbral_minimo * 1.3)
                    logger.info(
                        "TendenciaAgent: bajista moderado (%.1f) — umbral → %.2f",
                        _fuerza,
                        umbral_minimo,
                    )
            elif candidato == "BUY" and _t1h == "BAJISTA" and _fuerza >= 0.3:
                umbral_minimo = min(0.95, umbral_minimo * 1.2)
                logger.info(
                    "TendenciaAgent: 1h bajista (f=%.1f) — umbral endurecido → %.2f",
                    _fuerza,
                    umbral_minimo,
                )
            elif candidato == "SELL" and _cons == "ALCISTA":
                if _fuerza > 0.7:
                    candidato = "HOLD"
                    bloqueado_por = "tendencia_fuerte"
                    logger.info("TendenciaAgent: alcista fuerte (%.1f) — SELL bloqueado", _fuerza)
                elif _fuerza > 0.5:
                    umbral_minimo = min(0.95, umbral_minimo * 1.3)
                    logger.info(
                        "TendenciaAgent: alcista moderado (%.1f) — umbral → %.2f",
                        _fuerza,
                        umbral_minimo,
                    )
            elif candidato == "SELL" and _t1h == "ALCISTA" and _fuerza >= 0.3:
                umbral_minimo = min(0.95, umbral_minimo * 1.2)
                logger.info(
                    "TendenciaAgent: 1h alcista (f=%.1f) — umbral endurecido → %.2f",
                    _fuerza,
                    umbral_minimo,
                )

        # ── Filtro de correlación macro ───────────────────────────────────────
        if candidato == "BUY" and correlacion_out.get("alerta_macro"):
            _presion = correlacion_out.get("presion_bajista", 0)
            _sp500 = correlacion_out.get("sp500_cambio", 0.0)
            _dxy = correlacion_out.get("dxy_cambio", 0.0)
            logger.info(
                "→ Macro: SP500 %+.1f%%  DXY %+.1f%%  → presión bajista %d/4",
                _sp500,
                _dxy,
                _presion,
            )
            if _presion >= 3:
                candidato = "HOLD"
                bloqueado_por = "presion_macro"
                logger.info(
                    "CorrelacionAgent: presión macro fuerte (%d/4) — BUY bloqueado", _presion
                )
            elif _presion >= 2:
                umbral_minimo = min(0.95, umbral_minimo * 1.25)
                logger.info(
                    "CorrelacionAgent: presión macro moderada (%d/4) — umbral → %.2f",
                    _presion,
                    umbral_minimo,
                )

        # ── Filtro de volumen ─────────────────────────────────────────────────
        if candidato == "BUY":
            _vol_rel = volumen_out.get("volumen_relativo", 1.0)
            if volumen_out.get("no_comprar"):
                candidato = "HOLD"
                bloqueado_por = "volumen_bajista"
                logger.info(
                    "VolumenAgent: bajista confirmado (x%.1f vol) — BUY bloqueado", _vol_rel
                )
            elif volumen_out.get("movimiento_sospechoso"):
                umbral_minimo = min(0.95, umbral_minimo * 1.15)
                logger.info(
                    "VolumenAgent: volumen bajo (x%.1f) — umbral → %.2f", _vol_rel, umbral_minimo
                )

        # ── Filtro tipo de día ────────────────────────────────────────────────
        _day_type = day_type_out.get("day_type", "LATERAL")
        if candidato == "BUY" and _day_type == "BAJISTA":
            candidato = "HOLD"
            bloqueado_por = "day_type_bajista"
        elif candidato in ("BUY", "SELL") and _day_type == "LATERAL":
            umbral_minimo = min(0.95, umbral_minimo * 1.1)

        # Veto consenso cero desactivado — F3=0 ya penaliza la confianza cuando
        # ninguna estrategia apoya la dirección; el umbral actúa como guardián.
        if candidato in ("BUY", "SELL"):
            votos_a_favor = [v for v in votos_validos if v.get("signal") == candidato]
            if not votos_a_favor:
                logger.info(
                    "Sin consenso de estrategias (F3=0) — confianza=%.3f vs umbral=%.3f",
                    confianza,
                    umbral_minimo,
                )

        if confianza > umbral_minimo and candidato == "BUY":
            senal_final = "BUY"
        elif confianza > umbral_minimo and candidato == "SELL":
            senal_final = "SELL"
        else:
            senal_final = "HOLD"
            if candidato in ("BUY", "SELL") and bloqueado_por is None:
                bloqueado_por = "umbral"

        consenso = sum(1 for v in votos_validos if v.get("signal") == senal_final)
        total_votos = len(votos_validos)

        explicacion = (
            f"{senal_final}: score técnico {score_tecnico:+.2f}, "
            f"prob subida {prob_subida:.0%}, "
            f"consenso {consenso}/{total_votos}, "
            f"régimen {regimen}."
        )
        razon_completa = (
            f"Régimen: {regimen} | Sesión: {momento} | "
            f"Macro: {'OK' if macro_out.get('operar') else macro_out.get('razon', '?')} | "
            f"{explicacion}"
        )

        desglose = {
            "f1_tecnico": round(f1, 4),
            "f2_prediccion": round(f2, 4),
            "f3_consenso": round(f3, 4),
            "f4_regimen": round(f4, 4),
            "f5_sesion": round(f5, 4),
        }

        output = {
            "senal": senal_final,
            "confianza": round(confianza, 4),
            "umbral_usado": round(umbral_minimo, 4),
            "candidato_original": candidato_original,
            "bloqueado_por": bloqueado_por,
            "f1": round(f1, 4),
            "f2": round(f2, 4),
            "f3": round(f3, 4),
            "razon_tecnica": score_tecnico,
            "razon_predictiva": prob_subida,
            "riesgo_aprobado": operar,
            "explicacion": explicacion,
            "votos": votos,
            "estrategia_lider": estrategia_lider,
            "consenso": consenso,
            "regimen_actual": regimen,
            "momento_sesion": momento,
            "eventos_macro": macro_out.get("proximo_semana"),
            "pesos_usados": {k: round(v, 3) for k, v in dynamic_weights.items()},
            "razon_completa": razon_completa,
            "ajuste_tamanio": regime_out.get("ajuste_tamanio", 1.0),
            "desglose_confianza": desglose,
            "tendencia_1m": tendencia_out.get("tendencia_1m", "NEUTRAL"),
            "tendencia_15m": tendencia_out.get("tendencia_15m", "NEUTRAL"),
            "tendencia_1h": tendencia_out.get("tendencia_1h", "NEUTRAL"),
            "tendencia_consenso": tendencia_out.get("consenso", "NEUTRAL"),
            "tendencia_fuerza": tendencia_out.get("fuerza", 0.0),
            "correlacion_sp500": correlacion_out.get("sp500_cambio", 0.0),
            "correlacion_dxy": correlacion_out.get("dxy_cambio", 0.0),
            "correlacion_tnx": correlacion_out.get("tnx_cambio", 0.0),
            "presion_bajista": correlacion_out.get("presion_bajista", 0),
            "alerta_macro": correlacion_out.get("alerta_macro", False),
            "volumen_relativo": volumen_out.get("volumen_relativo", 1.0),
            "confirmacion_volumen": volumen_out.get("confirmacion", "NEUTRAL"),
            "day_type": day_type_out.get("day_type", "LATERAL"),
            "day_type_score": day_type_out.get("score", 0),
        }

        self.guardar_output(output, confianza)
        return output
