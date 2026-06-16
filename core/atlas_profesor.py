"""ATLASProfesor — genera notas Obsidian con feedback después de cada operación."""
import json
import logging
import yaml
from pathlib import Path
from datetime import datetime, timezone, timedelta

logger = logging.getLogger("ATLAS")

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"


def _leer_cfg() -> dict:
    try:
        return yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


class ATLASProfesor:
    def __init__(self):
        cfg = _leer_cfg()
        obs = cfg.get("obsidian", {})
        self._activo = bool(obs.get("activo", False))
        ruta = obs.get("vault_path", r"C:\ATLAS-Knowledge")
        self._vault = Path(ruta)

    @property
    def activo(self) -> bool:
        return self._activo

    @property
    def vault_path(self) -> Path:
        return self._vault

    # ── helpers internos ──────────────────────────────────────────────────────

    def _db(self):
        from data.db import connect
        return connect()

    def _leer_trade(self, trade_id: int) -> dict | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT id, direccion, precio_entrada, precio_salida, "
                "stop, take, pnl, fecha_apertura, fecha_cierre, motivo_cierre, "
                "estrategia_principal, contexto_mercado, "
                "slippage_pts, post_veredicto, razon_salida "
                "FROM trades WHERE id=?",
                (trade_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "direccion": row[1],
            "precio_entrada": row[2], "precio_salida": row[3],
            "stop": row[4], "take": row[5], "pnl": row[6],
            "fecha_apertura": row[7], "fecha_cierre": row[8],
            "motivo_cierre": row[9], "estrategia_principal": row[10],
            "contexto_mercado": row[11],
            "slippage_pts": row[12], "post_veredicto": row[13],
            "razon_salida": row[14],
        }

    def _leer_outputs_agentes(self, fecha_apertura: str) -> dict:
        """Devuelve los últimos outputs de cada agente en torno a la apertura."""
        agentes = ["TechnicalAgent", "PredictionAgent", "SignalAgent",
                   "RegimeAgent", "SessionAgent", "TendenciaAgent",
                   "CorrelacionAgent", "MacroAgent", "VolumenAgent"]
        resultado = {}
        with self._db() as conn:
            for nombre in agentes:
                row = conn.execute(
                    "SELECT output_json FROM agent_outputs "
                    "WHERE agent_name=? AND timestamp <= ? "
                    "ORDER BY timestamp DESC LIMIT 1",
                    (nombre, fecha_apertura),
                ).fetchone()
                if row:
                    try:
                        resultado[nombre] = json.loads(row[0])
                    except Exception:
                        resultado[nombre] = {}
        return resultado

    @staticmethod
    def _ts_utc_a_et(ts: str) -> str:
        """Convierte timestamp UTC de trades al formato de market_data (ET -04:00).

        market_data almacena '2026-06-02 10:06:00-04:00' (hora Eastern).
        trades almacena    '2026-06-02T13:19:20.701841+00:00' (UTC).
        SQLite compara lexicográficamente, por eso hay que normalizar.
        """
        try:
            dt = datetime.fromisoformat(ts.replace("T", " "))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            et = timezone(timedelta(hours=-4))
            return dt.astimezone(et).strftime("%Y-%m-%d %H:%M:%S-04:00")
        except Exception:
            return ts

    def _leer_precios_durante(self, fecha_apertura: str,
                               fecha_cierre: str) -> tuple[float, float]:
        """Retorna (max_high, min_low) de velas 1m entre apertura y cierre."""
        ap = self._ts_utc_a_et(fecha_apertura)
        ci = self._ts_utc_a_et(fecha_cierre)
        with self._db() as conn:
            row = conn.execute(
                "SELECT MAX(high), MIN(low) FROM market_data "
                "WHERE interval='1m' AND timestamp >= ? AND timestamp <= ?",
                (ap, ci),
            ).fetchone()
        hi = float(row[0]) if row and row[0] else 0.0
        lo = float(row[1]) if row and row[1] else 0.0
        return hi, lo

    def _calcular_duracion(self, apertura: str, cierre: str) -> float:
        try:
            fmt = "%Y-%m-%dT%H:%M:%S.%f" if "." in apertura else "%Y-%m-%dT%H:%M:%S"
            t0 = datetime.strptime(apertura[:19], "%Y-%m-%dT%H:%M:%S")
            t1 = datetime.strptime(cierre[:19], "%Y-%m-%dT%H:%M:%S")
            return round((t1 - t0).total_seconds() / 3600, 2)
        except Exception:
            return 0.0

    # ── lección automática ────────────────────────────────────────────────────

    def _generar_leccion(self, trade: dict, outputs: dict) -> str:
        pnl       = float(trade.get("pnl") or 0.0)
        direccion = trade.get("direccion", "")

        tech  = outputs.get("TechnicalAgent", {})
        pred  = outputs.get("PredictionAgent", {})
        sig   = outputs.get("SignalAgent", {})
        reg   = outputs.get("RegimeAgent", {})

        score_tec  = float(tech.get("score", 0.0))
        prob_subida = float(pred.get("probabilidad_subida", 0.5))
        regimen    = reg.get("regimen", "DESCONOCIDO")
        estrategia = trade.get("estrategia_principal", "?")

        # Contexto guardado al abrir (contra_tendencia_1h, consenso, etc.)
        ctx = {}
        try:
            import json as _json
            ctx = _json.loads(trade.get("contexto_mercado") or "{}")
        except Exception:
            pass
        contra_tend = bool(ctx.get("contra_tendencia_1h"))
        veredicto = trade.get("post_veredicto")
        slippage = trade.get("slippage_pts")

        # Slippage anómalo (windfall/desastre por hueco de monitoreo, ej. OP#76):
        # el PnL realizado NO refleja el setup. Juzgamos la operación por el PnL
        # al nivel teórico del bracket y avisamos explícito para no aprender la
        # conclusión equivocada.
        from data.db import es_slippage_anomalo, pnl_normalizado
        tamano = trade.get("tamano", 1)
        anomalo = es_slippage_anomalo(slippage)
        pnl_efectivo = pnl_normalizado(pnl, slippage, tamano) if anomalo else pnl
        aviso_anomalia = ""
        if anomalo:
            aviso_anomalia = (
                f"⚠️ ANOMALÍA — el resultado realizado (${pnl:+.0f}) NO refleja este "
                f"setup: fue slippage de {float(slippage):+.0f} pts por un hueco de "
                f"monitoreo (take/stop cruzado mientras el motor no evaluaba la "
                f"posición). Al nivel teórico del bracket habría sido ${pnl_efectivo:+.0f}. "
                f"NO usar como evidencia a favor/en contra del setup. ")

        # Post-mortem (precio 15/30/60 min después del cierre)
        post = ""
        if veredicto == "recuperaba":
            post = (" Post-mortem: el precio volvió a cruzar la entrada en "
                    "<60 min — el cierre fue PREMATURO, la operación se "
                    "habría recuperado.")
        elif veredicto == "seguia_mal":
            post = (" Post-mortem: el precio siguió en contra tras el cierre "
                    "— cortar la pérdida fue CORRECTO.")
        elif veredicto == "seguia_bien":
            post = (" Post-mortem: el precio siguió a favor tras el cierre — "
                    "la salida fue TEMPRANA, dejó ganancia en la mesa.")
        elif veredicto == "reversion":
            post = (" Post-mortem: el precio se dio la vuelta tras el cierre "
                    "— la salida fue OPORTUNA.")
        if slippage is not None and float(slippage) > 5:
            post += (f" Slippage de ejecución: {float(slippage):.1f} pts peor "
                     f"que el nivel teórico (guardia de 20s, no decisión).")

        if pnl_efectivo > 0:
            return (
                aviso_anomalia
                + f"La señal fue correcta. Condiciones ganadoras: "
                f"régimen={regimen}, score_técnico={score_tec:+.2f}, "
                f"prob_subida={prob_subida:.0%}, estrategia={estrategia}."
                + post
            )

        # Operación perdedora — detectar contradicciones
        contradicciones = []

        if direccion == "SELL" and score_tec > 0.3:
            contradicciones.append(
                f"Score técnico (+{score_tec:.2f}) contradecía la señal SELL"
            )
        if direccion == "BUY" and prob_subida < 0.45:
            contradicciones.append(
                f"LSTM predecía bajada ({prob_subida:.0%} prob subida) contra señal BUY"
            )
        if "TENDENCIA" in regimen:
            # Detectar si la dirección va contra la tendencia implícita
            if "ALCI" in regimen and direccion == "SELL":
                contradicciones.append(
                    f"Régimen {regimen} indica tendencia alcista — señal SELL contraria"
                )
            elif "BAJI" in regimen and direccion == "BUY":
                contradicciones.append(
                    f"Régimen {regimen} indica tendencia bajista — señal BUY contraria"
                )
        if contra_tend:
            contradicciones.append(
                "La entrada iba CONTRA la tendencia 1h ya alertada al abrir "
                "(contra_tendencia_1h=true) — riesgo conocido de antemano"
            )
        if not contradicciones:
            contradicciones.append(
                "No se detectaron contradicciones evidentes en los indicadores. "
                "El mercado se movió en contra sin señales previas claras."
            )

        return (aviso_anomalia + "Contradicciones detectadas: "
                + "; ".join(contradicciones) + "." + post)

    # ── tabla de votos ────────────────────────────────────────────────────────

    def _tabla_votos(self, outputs: dict) -> str:
        sig = outputs.get("SignalAgent", {})
        votos = sig.get("votos", {})
        if not votos:
            return "_Sin datos de votos disponibles._"
        lineas = ["| Estrategia | Señal | Confianza | Peso |",
                  "|------------|-------|-----------|------|"]
        for nombre, v in votos.items():
            lineas.append(
                f"| {nombre} | {v.get('signal','?')} "
                f"| {float(v.get('confidence', 0)):.0%} "
                f"| {float(v.get('weight', 0)):.2f} |"
            )
        return "\n".join(lineas)

    # ── método principal ──────────────────────────────────────────────────────

    def registrar_operacion(self, trade_id: int):
        if not self._activo:
            return
        try:
            self._registrar(trade_id)
        except Exception as exc:
            logger.error(f"ATLASProfesor.registrar_operacion error: {exc}", exc_info=True)

    def registrar_pendientes(self) -> int:
        """Barrido desde DB: genera la nota de toda operación cerrada que no
        la tenga aún. Espera a post_etiquetado=1 para que la lección incluya
        el veredicto del post-mortem (~60-75 min tras el cierre). Idempotente
        (clave: existencia del archivo) — cubre TODOS los caminos de cierre,
        incluido el Guardia, y sobrevive reinicios."""
        if not self._activo:
            return 0
        try:
            with self._db() as conn:
                rows = conn.execute(
                    "SELECT id, direccion, fecha_apertura FROM trades "
                    "WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                    "AND pnl IS NOT NULL AND post_etiquetado=1 "
                    "ORDER BY id DESC LIMIT 100"
                ).fetchall()
        except Exception as exc:
            logger.warning(f"ATLASProfesor.registrar_pendientes query: {exc}")
            return 0
        ops_dir = self._vault / "Operaciones"
        generadas = 0
        for tid, direccion, apertura in rows:
            nombre = f"{(apertura or '')[:10]}-OP{tid:03d}-{direccion}.md"
            if (ops_dir / nombre).exists():
                continue
            try:
                self._registrar(tid)
                generadas += 1
            except Exception as exc:
                logger.warning(f"ATLASProfesor pendiente #{tid}: {exc}")
        return generadas

    def _registrar(self, trade_id: int):
        trade = self._leer_trade(trade_id)
        if not trade:
            logger.warning(f"ATLASProfesor: trade {trade_id} no encontrado.")
            return

        apertura = trade["fecha_apertura"] or ""
        cierre   = trade["fecha_cierre"]   or ""
        outputs  = self._leer_outputs_agentes(apertura)

        # Métricas durante la operación
        hi, lo      = self._leer_precios_durante(apertura, cierre)
        precio_ent  = float(trade["precio_entrada"] or 0)
        precio_sal  = float(trade["precio_salida"]  or 0)
        stop        = float(trade["stop"]           or 0)
        take        = float(trade["take"]           or 0)
        pnl         = float(trade["pnl"]            or 0)
        direccion   = trade["direccion"]
        motivo      = trade["motivo_cierre"] or "?"

        if direccion == "BUY":
            mfe = round(hi - precio_ent, 2) if hi else 0.0
            mae = round(precio_ent - lo,  2) if lo else 0.0
        else:
            mfe = round(precio_ent - lo,  2) if lo else 0.0
            mae = round(hi - precio_ent,  2) if hi else 0.0

        duracion        = self._calcular_duracion(apertura, cierre)
        dist_stop       = round(abs(precio_ent - stop), 2)
        dist_take       = round(abs(precio_ent - take), 2)
        resultado       = "WIN" if pnl > 0 else "LOSS"

        # Datos de agentes
        tech  = outputs.get("TechnicalAgent", {})
        pred  = outputs.get("PredictionAgent", {})
        sig   = outputs.get("SignalAgent", {})
        reg   = outputs.get("RegimeAgent", {})
        sess  = outputs.get("SessionAgent", {})

        score_tec   = float(tech.get("score", 0.0))
        prob_subida = float(pred.get("probabilidad_subida", 0.5))
        confianza   = float(sig.get("confianza", 0.0))
        regimen     = reg.get("regimen", "?")
        momento     = sess.get("momento", "?")
        tend        = outputs.get("TendenciaAgent", {})
        tend_1m_val  = tend.get("tendencia_1m",  "—")
        tend_15m_val = tend.get("tendencia_15m", "—")
        tend_1h_val  = tend.get("tendencia_1h",  "—")
        tend_cons    = tend.get("consenso",       "—")
        corr        = outputs.get("CorrelacionAgent", {})
        macro_obs   = outputs.get("MacroAgent", {})
        corr_sp500  = corr.get("sp500_cambio",    0.0)
        corr_dxy    = corr.get("dxy_cambio",      0.0)
        corr_pres   = corr.get("presion_bajista",  0)
        vix_val     = macro_obs.get("vix_actual",  0.0)
        vol_out     = outputs.get("VolumenAgent", {})
        vol_rel_val = vol_out.get("volumen_relativo", 0.0)
        vol_conf    = vol_out.get("confirmacion",     "—")
        estrategia  = trade.get("estrategia_principal") or sig.get("estrategia_lider") or "?"
        tabla_votos = self._tabla_votos(outputs)
        leccion     = self._generar_leccion(trade, outputs)

        # Formatear fechas
        try:
            fecha_str  = apertura[:10]
            hora_ap    = apertura[11:16]
            hora_ci    = cierre[11:16]
        except Exception:
            fecha_str = hora_ap = hora_ci = "?"

        # ── Generar markdown ──────────────────────────────────────────────────
        contenido = f"""# Operación #{trade["id"]:03d} — {direccion} — {fecha_str}

## Resumen
| Campo | Valor |
|-------|-------|
| Dirección | {direccion} |
| Entrada | {precio_ent:,.2f} a las {hora_ap} |
| Salida | {precio_sal:,.2f} a las {hora_ci} |
| Duración | {duracion} horas |
| PnL | ${pnl:+.2f} USD |
| Resultado | **{resultado}** |
| Motivo cierre | {motivo} |

## Por qué entró ATLAS
- Confianza: {confianza:.0%} (umbral: 45%)
- Score técnico: {score_tec:+.3f}
- Predicción LSTM: {prob_subida:.0%} probabilidad subida
- Estrategia candidata: {estrategia}
- Régimen: {regimen}
- Sesión: {momento}

## Tendencia al entrar
- 1min: {tend_1m_val}
- 15min: {tend_15m_val}
- 1h: {tend_1h_val}
- Consenso: {tend_cons}

## Contexto macro al entrar
- SP500: {corr_sp500:+.2f}%
- DXY: {corr_dxy:+.2f}%
- VIX: {vix_val:.1f}
- Presión bajista: {corr_pres}/4

## Volumen al entrar
- Volumen relativo: {vol_rel_val:.1f}x promedio
- Confirmación: {vol_conf}

## Votos de estrategias
{tabla_votos}

## Durante la operación
- Precio máximo favorable: {mfe:+.2f} pts a favor
- Precio máximo adverso: {mae:.2f} pts en contra
- Stop Loss: {stop:,.2f} ({dist_stop:.2f} pts de distancia)
- Take Profit: {take:,.2f} ({dist_take:.2f} pts de distancia)

## Lección aprendida
{leccion}

## Momentos críticos
{self._momentos_criticos(apertura, cierre, precio_ent, direccion)}

## Experimento Trailing Stop
{self._seccion_trailing(trade["id"], pnl, direccion, precio_ent)}

## Etapa 2 — Apex (sombra)
{self._seccion_apex_shadow(trade["id"])}

## Tags
#{direccion} #{resultado} #{regimen} #{motivo}

## Conexiones
[[Sesiones/{fecha_str}]]
[[Wiki/regimenes-de-mercado#{regimen}]]
"""

        # ── Guardar nota de operación ─────────────────────────────────────────
        ops_dir = self._vault / "Operaciones"
        ops_dir.mkdir(parents=True, exist_ok=True)
        nombre = f"{fecha_str}-OP{trade['id']:03d}-{direccion}.md"
        (ops_dir / nombre).write_text(contenido, encoding="utf-8")
        logger.info(f"ATLASProfesor: nota guardada → Operaciones/{nombre}")

        # ── Actualizar sesión del día ─────────────────────────────────────────
        self._actualizar_sesion(fecha_str, trade, resultado, pnl)

        # ── Actualizar wiki de estrategias ────────────────────────────────────
        self._actualizar_wiki_estrategia(estrategia, resultado, pnl)

        # ── Actualizar rendimiento acumulado por régimen ──────────────────────
        self._actualizar_rendimiento_regimen(regimen, direccion, resultado, pnl)

        # ── Actualizar tabla de patrones en historial-operaciones.md ─────────
        self._actualizar_historial_patrones(
            trade, regimen, resultado, pnl, fecha_str, hora_ap)

    # ── sesión diaria ─────────────────────────────────────────────────────────

    def _actualizar_sesion(self, fecha: str, trade: dict,
                            resultado: str, pnl: float):
        ses_dir = self._vault / "Sesiones"
        ses_dir.mkdir(parents=True, exist_ok=True)
        ruta = ses_dir / f"{fecha}.md"

        fila = (f"| [[Operaciones/{fecha}-OP{trade['id']:03d}-{trade['direccion']}.md"
                f"|OP{trade['id']:03d}]] "
                f"| {trade['direccion']} | {float(trade['precio_entrada'] or 0):,.2f} "
                f"| {float(trade['precio_salida'] or 0):,.2f} "
                f"| **{resultado}** | ${pnl:+.2f} |")

        if ruta.exists():
            texto = ruta.read_text(encoding="utf-8")
            texto += f"\n{fila}"
            ruta.write_text(texto, encoding="utf-8")
        else:
            # Calcular rango NQ del día desde la DB
            rango_str = self._rango_dia(fecha)
            texto = f"""# Sesión {fecha}

## Rango NQ del día
{rango_str}

## Operaciones del día
| Ref | Dir | Entrada | Salida | Resultado | PnL |
|-----|-----|---------|--------|-----------|-----|
{fila}
"""
            ruta.write_text(texto, encoding="utf-8")

    def _rango_dia(self, fecha: str) -> str:
        try:
            with self._db() as conn:
                row = conn.execute(
                    "SELECT MAX(high), MIN(low) FROM market_data "
                    "WHERE interval='1m' AND timestamp LIKE ?",
                    (fecha + "%",),
                ).fetchone()
            if row and row[0]:
                return f"Máximo: {float(row[0]):,.2f} | Mínimo: {float(row[1]):,.2f}"
        except Exception:
            pass
        return "_Sin datos de mercado para este día._"

    # ── wiki estrategias ──────────────────────────────────────────────────────

    def _actualizar_wiki_estrategia(self, estrategia: str,
                                     resultado: str, pnl: float):
        """Mantiene Wiki/rendimiento-estrategias.md con estadísticas en vivo
        por estrategia (mismo patrón STATS-JSON que
        _actualizar_rendimiento_regimen)."""
        if not estrategia:
            return
        wiki_dir = self._vault / "Wiki"
        wiki_dir.mkdir(parents=True, exist_ok=True)
        ruta = wiki_dir / "rendimiento-estrategias.md"

        stats: dict = {}
        if ruta.exists():
            import json as _json
            texto = ruta.read_text(encoding="utf-8")
            m = __import__("re").search(r"<!--STATS:(.*?)-->", texto, __import__("re").DOTALL)
            if m:
                try:
                    stats = _json.loads(m.group(1))
                except Exception:
                    stats = {}

        if estrategia not in stats:
            stats[estrategia] = {"wins": 0, "losses": 0, "ganancia_bruta": 0.0, "perdida_bruta": 0.0}
        stats[estrategia]["wins"]   += 1 if resultado == "WIN" else 0
        stats[estrategia]["losses"] += 1 if resultado == "LOSS" else 0
        if pnl >= 0:
            stats[estrategia]["ganancia_bruta"] = round(stats[estrategia]["ganancia_bruta"] + pnl, 2)
        else:
            stats[estrategia]["perdida_bruta"] = round(stats[estrategia]["perdida_bruta"] + abs(pnl), 2)

        lineas_tabla = [
            "| Estrategia | Wins | Losses | WR | Profit Factor | PnL total |",
            "|------------|------|--------|----|--------------:|----------:|",
        ]
        for k, v in sorted(stats.items()):
            total = v["wins"] + v["losses"]
            wr    = v["wins"] / total if total > 0 else 0
            pnl_total = round(v["ganancia_bruta"] - v["perdida_bruta"], 2)
            pf = (v["ganancia_bruta"] / v["perdida_bruta"]) if v["perdida_bruta"] > 0 else float("inf")
            pf_str = f"{pf:.2f}" if pf != float("inf") else "inf"
            lineas_tabla.append(
                f"| {k} | {v['wins']} | {v['losses']} | {wr:.0%} | {pf_str} | ${pnl_total:+.2f} |"
            )

        import json as _json2
        stats_json = _json2.dumps(stats, ensure_ascii=False)
        contenido = (
            "# Rendimiento por estrategia — actualizado automáticamente\n\n"
            + "\n".join(lineas_tabla)
            + f"\n\n<!--STATS:{stats_json}-->\n"
        )
        ruta.write_text(contenido, encoding="utf-8")

    # ── momentos críticos ─────────────────────────────────────────────────────

    def _momentos_criticos(self, fecha_apertura: str, fecha_cierre: str,
                            precio_entrada: float, direccion: str) -> str:
        """Top 5 movimientos de 1 minuto durante la operación."""
        try:
            ap = self._ts_utc_a_et(fecha_apertura)
            ci = self._ts_utc_a_et(fecha_cierre)
            with self._db() as conn:
                rows = conn.execute(
                    "SELECT timestamp, open, close FROM market_data "
                    "WHERE interval='1m' AND timestamp >= ? AND timestamp <= ? "
                    "ORDER BY timestamp ASC",
                    (ap, ci)
                ).fetchall()
        except Exception as exc:
            logger.debug("_momentos_criticos query error: %s", exc)
            return "_Sin datos de market_data para este período._"

        if not rows:
            return "_Sin velas 1m disponibles para este período._"

        # Calcular movimiento por vela: close - open (con signo)
        candles = []
        for ts_str, open_p, close_p in rows:
            try:
                mov = float(close_p) - float(open_p)
                candles.append((ts_str, float(open_p), float(close_p), mov))
            except Exception:
                pass

        if not candles:
            return "_Sin datos válidos de velas._"

        # Top 5 por magnitud absoluta
        top5 = sorted(candles, key=lambda x: abs(x[3]), reverse=True)[:5]
        # Ordenar cronológicamente para leer mejor
        top5.sort(key=lambda x: x[0])

        def _contexto(ts_str: str, mov: float) -> str:
            # Hora ET desde el timestamp (formato "YYYY-MM-DD HH:MM:SS-04:00")
            try:
                hora_et = int(ts_str[11:13])
                min_et  = int(ts_str[14:16])
                hora_f  = hora_et + min_et / 60
            except Exception:
                hora_f = 12.0

            # Momento de sesión
            if 9.5 <= hora_f < 10.0:
                sesion = "Apertura NY"
            elif 10.0 <= hora_f < 12.0:
                sesion = "Media mañana"
            elif 12.0 <= hora_f < 13.5:
                sesion = "Almuerzo NY"
            elif 13.5 <= hora_f < 15.0:
                sesion = "Tarde NY"
            elif 15.0 <= hora_f < 16.0:
                sesion = "Cierre NY"
            else:
                sesion = "Fuera horario"

            # Impacto respecto a la dirección de la operación
            if direccion == "BUY":
                impacto = "favorable" if mov > 0 else "adverso"
            else:
                impacto = "favorable" if mov < 0 else "adverso"

            tipo = "Spike" if mov > 0 else "Drop"
            return f"{tipo} {sesion} — {impacto}"

        lineas = [
            "| Hora ET | Precio | Movimiento | Contexto |",
            "|---------|--------|------------|---------|",
        ]
        for ts_str, open_p, close_p, mov in top5:
            hora_et = ts_str[11:16] if len(ts_str) >= 16 else "?"
            signo   = "+" if mov >= 0 else ""
            lineas.append(
                f"| {hora_et} | {close_p:,.2f} | {signo}{mov:.0f} pts | {_contexto(ts_str, mov)} |"
            )

        return "\n".join(lineas)

    # ── sección trailing stop experimental ───────────────────────────────────

    def _seccion_trailing(self, trade_id: int, pnl: float,
                           direccion: str, precio_entrada: float) -> str:
        try:
            from core.trailing_experimentador import TrailingExperimentador
            cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
            ts  = cfg.get("trailing_stop", {})
            nivel = int(ts.get("nivel_actual", 100))
            res   = ts.get("resultados", {}).get(f"nivel_{nivel}", {})

            # Buscar max ganancia desde market_data durante la op
            max_ganancia = 0.0
            try:
                with self._db() as conn:
                    row = conn.execute(
                        "SELECT fecha_apertura, fecha_cierre FROM trades WHERE id=?",
                        (trade_id,)).fetchone()
                    if row and row[0] and row[1]:
                        ap_et = self._ts_utc_a_et(row[0])
                        ci_et = self._ts_utc_a_et(row[1])
                        col = "high" if direccion == "BUY" else "low"
                        extreme = conn.execute(
                            f"SELECT {'MAX' if direccion == 'BUY' else 'MIN'}({col}) "
                            "FROM market_data WHERE interval='1m' "
                            "AND timestamp >= ? AND timestamp <= ?",
                            (ap_et, ci_et)).fetchone()
                        if extreme and extreme[0]:
                            max_ganancia = abs(float(extreme[0]) - precio_entrada)
            except Exception:
                pass

            pnl_pts = pnl / 2.0
            pct_cap = round(pnl_pts / max_ganancia * 100, 1) if max_ganancia > 0 else 0.0
            ops_niv = res.get("ops", 0)
            ops_req = int(ts.get("ops_por_nivel", 3))

            conclusion_parcial = (
                f"Nivel {nivel} pts: {ops_niv}/{ops_req} ops completadas, "
                f"PnL promedio ${res.get('pnl_promedio', 0):+.2f}"
                if ops_niv > 0 else f"Primera op con nivel {nivel} pts"
            )

            return (
                f"- Nivel usado: {nivel} pts\n"
                f"- Ganancia máxima alcanzada: +${max_ganancia:.2f} ({max_ganancia:.0f} pts)\n"
                f"- Ganancia capturada: {pct_cap}%\n"
                f"- Conclusión parcial: {conclusion_parcial}"
            )
        except Exception as exc:
            logger.debug("_seccion_trailing error: %s", exc)
            return "- Datos no disponibles"

    def _seccion_apex_shadow(self, trade_id: int) -> str:
        """ETAPA 2 (modo sombra): cómo afectó esta operación al riesgo de una
        cuenta Apex $50K hipotética (trailing drawdown / daily loss). No se impone
        nada — es medición para que el cerebro aprenda. Ver Wiki/plan-transicion-apex."""
        try:
            from data.db import apex_shadow_de_trade, apex_shadow_recalcular
            d = apex_shadow_de_trade(trade_id)
            if d is None:
                # Aún no calculada: recalcular el barrido y reintentar
                apex_shadow_recalcular()
                d = apex_shadow_de_trade(trade_id)
            if d is None:
                return "- Datos de sombra no disponibles"

            equity = d["equity_after"]; cuenta = d["cuenta"]
            margen = d["dist_threshold"]; objetivo = cuenta + 3000
            mfe = d.get("mfe_pts") or 0.0; mae = d.get("mae_pts") or 0.0
            estado_tr = "❌ BREACH (eliminada)" if d["breach_trailing"] else "✅ ok"
            estado_dll = "❌ BREACH" if d["breach_dll"] else "✅ ok"
            return (
                f"> Medición no impositiva (trailing INTRADÍA con MFE/MAE): qué "
                f"riesgo tendría esto en una cuenta Apex ${cuenta:,.0f}.\n"
                f"- Equity sombra tras la op: ${equity:,.2f} "
                f"(objetivo ${objetivo:,.0f}, progreso ${equity - cuenta:+,.2f})\n"
                f"- Excursión intradía: +{mfe:.0f} pts favorable / −{mae:.0f} pts adversa\n"
                f"- Pico intradía (incl. no realizado): ${d['peak']:,.2f} | Umbral de "
                f"eliminación (trailing): ${d['threshold']:,.2f}\n"
                f"- Margen mínimo al trailing (punto más bajo intradía): "
                f"${margen:,.2f} {estado_tr}\n"
                f"- Pérdida acumulada del día (daily loss): ${d['daily_loss']:,.2f} "
                f"{estado_dll}"
            )
        except Exception as exc:
            logger.debug("_seccion_apex_shadow error: %s", exc)
            return "- Datos de sombra no disponibles"

    def _resumen_apex_shadow(self) -> str:
        """Estado global de la cuenta Apex sombra para el resumen diario — así el
        cerebro ve cada día cómo le iría bajo reglas Apex (Etapa 2, modo sombra)."""
        try:
            from data.db import apex_shadow_recalcular
            s = apex_shadow_recalcular()
            cons = (f"{s['mejor_dia_pct']:.0%}" if s["mejor_dia_pct"] is not None
                    else "n/a")
            cons_estado = "✅" if s["consistencia_ok"] else "⚠️ viola"
            return (
                f"> Medición no impositiva (cuenta Apex ${s['cuenta']:,.0f}). "
                f"Ver [[Wiki/plan-transicion-apex]].\n"
                f"| Métrica | Valor |\n|---|---|\n"
                f"| Equity sombra | ${s['equity']:,.2f} (objetivo ${s['objetivo']:,.0f}) |\n"
                f"| Progreso al objetivo | ${s['progreso_objetivo']:+,.2f} de +$3,000 |\n"
                f"| Margen al trailing | ${s['margen_trailing']:,.2f} "
                f"(mín histórico ${s['min_margen_historico'] or 0:,.2f}) |\n"
                f"| Breaches trailing / DLL | {s['breaches_trailing']} / {s['breaches_dll']} |\n"
                f"| Consistencia (mejor día) | {cons} de {s['consistencia_pct_limite']:.0%} "
                f"límite {cons_estado} |\n"
            )
        except Exception as exc:
            logger.debug("_resumen_apex_shadow: %s", exc)
            return "_Estado sombra no disponible._"

    # ── tabla de patrones ────────────────────────────────────────────────────

    def _actualizar_historial_patrones(self, trade: dict, regimen: str,
                                        resultado: str, pnl: float,
                                        fecha_str: str, hora_ap: str):
        """Agrega fila a Wiki/historial-operaciones.md tabla de patrones."""
        historial = self._vault / "Wiki" / "historial-operaciones.md"
        if not historial.exists():
            return
        try:
            direccion  = trade.get("direccion", "?")
            estrategia = trade.get("estrategia_principal", "?")
            hora_utc   = hora_ap[:5] if hora_ap else "?"
            icono      = "WIN" if pnl > 0 else "LOSS"
            leccion    = f"{icono} {estrategia} en {regimen}"

            nueva_fila = (
                f"| {fecha_str} | {direccion} | {regimen} | {hora_utc} UTC "
                f"| {icono} ${pnl:+.2f} | {leccion} |"
            )

            MARKER = "## Patrones por dirección y régimen"
            texto  = historial.read_text(encoding="utf-8")

            if MARKER in texto:
                lines = texto.split("\n")
                last  = next((i for i in range(len(lines) - 1, -1, -1)
                               if lines[i].startswith("|")), None)
                if last is not None:
                    lines.insert(last + 1, nueva_fila)
                    historial.write_text("\n".join(lines), encoding="utf-8")
            else:
                tabla = (
                    f"\n\n{MARKER}\n\n"
                    "| Fecha | Dir | Régimen | Hora | Resultado | Lección |\n"
                    "|-------|-----|---------|------|-----------|--------|\n"
                    f"{nueva_fila}\n"
                )
                historial.write_text(texto + tabla, encoding="utf-8")

            logger.info("ATLASProfesor: patron registrado en historial-operaciones.md")
        except Exception as exc:
            logger.error("ATLASProfesor._actualizar_historial_patrones: %s", exc)

    # ── resumen diario ────────────────────────────────────────────────────────

    def generar_resumen_diario(self, fecha: str | None = None):
        if not self._activo:
            return
        try:
            self._resumen_diario(fecha)
        except Exception as exc:
            logger.error("generar_resumen_diario: %s", exc, exc_info=True)

    def _resumen_diario(self, fecha: str | None = None):
        hoy = fecha or datetime.now(timezone.utc).strftime("%Y-%m-%d")

        with self._db() as conn:
            trades = conn.execute(
                "SELECT id, direccion, precio_entrada, precio_salida, pnl, "
                "motivo_cierre, estrategia_principal, fecha_apertura, fecha_cierre "
                "FROM trades "
                "WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                "AND fecha_apertura LIKE ?",
                (hoy + "%",),
            ).fetchall()

        wins   = [t for t in trades if (t[4] or 0) > 0]
        losses = [t for t in trades if (t[4] or 0) <= 0]
        n      = len(trades)
        pnl_total = sum(float(t[4] or 0) for t in trades)

        if n == 0:
            sin_ops = (
                f"# Resumen {hoy}\n\n"
                "_Sin operaciones registradas este día._\n"
            )
            ruta = self._vault / "Sesiones" / f"{hoy}-resumen-diario.md"
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(sin_ops, encoding="utf-8")
            logger.info("ATLASProfesor: resumen diario (sin ops) → %s", ruta.name)
            return

        mejor = max(trades, key=lambda t: float(t[4] or 0))
        peor  = min(trades, key=lambda t: float(t[4] or 0))

        # Estrategia más rentable del día
        from collections import defaultdict
        pnl_est: dict = defaultdict(float)
        cnt_est: dict = defaultdict(int)
        for t in trades:
            est = t[6] or "?"
            pnl_est[est] += float(t[4] or 0)
            cnt_est[est] += 1
        est_top = max(pnl_est, key=lambda k: pnl_est[k])

        # Motivo de cierre más frecuente
        motivos: dict = defaultdict(int)
        for t in trades:
            motivos[t[5] or "?"] += 1
        motivo_top = max(motivos, key=lambda k: motivos[k])

        # Tabla de trades del día
        filas_tabla = []
        for t in trades:
            resultado = "WIN" if (t[4] or 0) > 0 else "LOSS"
            hora_ap   = str(t[7])[11:16] if t[7] else "?"
            hora_ci   = str(t[8])[11:16] if t[8] else "?"
            filas_tabla.append(
                f"| {t[0]} | {t[1]} | {float(t[2] or 0):,.2f} | "
                f"{float(t[3] or 0):,.2f} | {hora_ap}→{hora_ci} "
                f"| **{resultado}** | ${float(t[4] or 0):+.2f} | {t[5] or '?'} |"
            )

        # Lección del día
        if n > 0 and len(wins) / n > 0.75:
            leccion = (
                f"Día ganador: WR {len(wins)/n:.0%}. "
                f"La estrategia {est_top} fue la más efectiva (${pnl_est[est_top]:+.2f}). "
                f"Repetir condiciones de {est_top} en próximas sesiones."
            )
        elif len(losses) > len(wins):
            leccion = (
                f"Día difícil: {len(losses)} pérdidas vs {len(wins)} ganancias. "
                f"Cierre más frecuente: '{motivo_top}' ({motivos[motivo_top]}x). "
                f"Revisar filtros de entrada antes de sesión de mañana."
            )
        else:
            leccion = (
                f"Día mixto: WR {len(wins)/n:.0%}. "
                f"PnL neto ${pnl_total:+.2f}. "
                f"Seguir monitoreando {est_top}."
            )

        contenido = f"""# Resumen diario — {hoy}
> Generado automáticamente al cierre del mercado (16:10 ET)

## Estadísticas del día
| Métrica | Valor |
|---------|-------|
| Operaciones | {n} |
| Ganadoras | {len(wins)} |
| Perdedoras | {len(losses)} |
| Win Rate | {len(wins)/n:.0%} |
| PnL total | ${pnl_total:+.2f} |
| Mejor trade | OP#{mejor[0]} ${float(mejor[4] or 0):+.2f} ({mejor[1]}) |
| Peor trade | OP#{peor[0]} ${float(peor[4] or 0):+.2f} ({peor[1]}) |

## Estrategia del día
- Más rentable: **{est_top}** (${pnl_est[est_top]:+.2f} en {cnt_est[est_top]} ops)
- Cierre dominante: `{motivo_top}` × {motivos[motivo_top]}

## Detalle operaciones
| ID | Dir | Entrada | Salida | Horario | Resultado | PnL | Motivo |
|----|-----|---------|--------|---------|-----------|-----|--------|
{chr(10).join(filas_tabla)}

## Lección del día
{leccion}

## Estado Apex (sombra)
{self._resumen_apex_shadow()}

## Para mañana
- Rango NQ hoy: {self._rango_dia(hoy)}
- Próxima sesión: revisar régimen y volumen a la apertura (9:30 ET)

[[Sesiones/{hoy}]]
[[Wiki/plan-transicion-apex]]
"""
        ruta = self._vault / "Sesiones" / f"{hoy}-resumen-diario.md"
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(contenido, encoding="utf-8")
        logger.info("ATLASProfesor: resumen diario → %s", ruta.name)

    # ── rendimiento acumulado por régimen ─────────────────────────────────────

    def _actualizar_rendimiento_regimen(self, regimen: str, direccion: str,
                                         resultado: str, pnl: float):
        """Mantiene Wiki/rendimiento-regimenes.md con estadísticas por régimen."""
        if not regimen or regimen in ("?", "DESCONOCIDO"):
            return
        ruta = self._vault / "Wiki" / "rendimiento-regimenes.md"
        ruta.parent.mkdir(parents=True, exist_ok=True)

        # Leer o inicializar el archivo de stats estructuradas
        stats: dict = {}
        if ruta.exists():
            import json as _json
            texto = ruta.read_text(encoding="utf-8")
            m = __import__("re").search(r"<!--STATS:(.*?)-->", texto, __import__("re").DOTALL)
            if m:
                try:
                    stats = _json.loads(m.group(1))
                except Exception:
                    stats = {}

        clave = f"{regimen}|{direccion}"
        if clave not in stats:
            stats[clave] = {"wins": 0, "losses": 0, "pnl": 0.0}
        stats[clave]["wins"]   += 1 if resultado == "WIN" else 0
        stats[clave]["losses"] += 1 if resultado == "LOSS" else 0
        stats[clave]["pnl"]    = round(stats[clave]["pnl"] + pnl, 2)

        # Construir tabla markdown
        lineas_tabla = [
            "| Régimen | Dir | Wins | Losses | WR | PnL total |",
            "|---------|-----|------|--------|----|-----------|",
        ]
        for k, v in sorted(stats.items()):
            reg_k, dir_k = k.split("|", 1)
            total = v["wins"] + v["losses"]
            wr    = v["wins"] / total if total > 0 else 0
            lineas_tabla.append(
                f"| {reg_k} | {dir_k} | {v['wins']} | {v['losses']} "
                f"| {wr:.0%} | ${v['pnl']:+.2f} |"
            )

        import json as _json2
        stats_json = _json2.dumps(stats, ensure_ascii=False)
        contenido = (
            "# Rendimiento por régimen — actualizado automáticamente\n\n"
            + "\n".join(lineas_tabla)
            + f"\n\n<!--STATS:{stats_json}-->\n"
        )
        ruta.write_text(contenido, encoding="utf-8")

    # ── resumen semanal ───────────────────────────────────────────────────────

    def generar_resumen_semanal(self):
        if not self._activo:
            return
        try:
            self._resumen_semanal()
        except Exception as exc:
            logger.error(f"ATLASProfesor.generar_resumen_semanal error: {exc}",
                         exc_info=True)

    def _resumen_semanal(self):
        from datetime import timedelta
        hoy   = datetime.now(timezone.utc)
        lunes = (hoy - timedelta(days=hoy.weekday())).strftime("%Y-%m-%d")
        hoy_s = hoy.strftime("%Y-%m-%d")

        with self._db() as conn:
            trades = conn.execute(
                "SELECT id, direccion, precio_entrada, precio_salida, pnl, "
                "motivo_cierre, estrategia_principal, fecha_apertura "
                "FROM trades "
                "WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                "AND fecha_apertura >= ? AND fecha_apertura <= ?",
                (lunes, hoy_s + "T23:59:59"),
            ).fetchall()

        if not trades:
            logger.info("ATLASProfesor: sin operaciones esta semana para resumir.")
            return

        total  = len(trades)
        wins   = [t for t in trades if (t[4] or 0) > 0]
        losses = [t for t in trades if (t[4] or 0) <= 0]
        pnl_total = sum(float(t[4] or 0) for t in trades)

        mejor = max(trades, key=lambda t: float(t[4] or 0))
        peor  = min(trades, key=lambda t: float(t[4] or 0))

        # Estrategia más rentable
        from collections import defaultdict
        pnl_x_est: dict = defaultdict(float)
        for t in trades:
            pnl_x_est[t[6] or "?"] += float(t[4] or 0)
        est_rentable = max(pnl_x_est, key=lambda k: pnl_x_est[k])

        # Patrón más frecuente en pérdidas
        motivos: dict = defaultdict(int)
        for t in losses:
            motivos[t[5] or "?"] += 1
        patron_perdidas = max(motivos, key=lambda k: motivos[k]) if motivos else "—"

        lección = (
            f"Esta semana predominó el patrón '{patron_perdidas}' en las pérdidas. "
            f"La estrategia más rentable fue {est_rentable} "
            f"(PnL: ${pnl_x_est[est_rentable]:+.2f})."
        )

        contenido = f"""# Resumen semana {lunes} → {hoy_s}

## Estadísticas
| Métrica | Valor |
|---------|-------|
| Total operaciones | {total} |
| Ganadoras | {len(wins)} |
| Perdedoras | {len(losses)} |
| Win rate | {len(wins)/total:.0%} |
| PnL total | ${pnl_total:+.2f} |

## Mejor operación
[[Operaciones/{mejor[7][:10]}-OP{mejor[0]:03d}-{mejor[1]}.md]] — PnL: ${float(mejor[4] or 0):+.2f}

## Peor operación
[[Operaciones/{peor[7][:10]}-OP{peor[0]:03d}-{peor[1]}.md]] — PnL: ${float(peor[4] or 0):+.2f}

## Estrategia más rentable
**{est_rentable}** — PnL: ${pnl_x_est[est_rentable]:+.2f}

## Patrón más frecuente en pérdidas
`{patron_perdidas}` — {motivos.get(patron_perdidas, 0)} veces

## Lección principal de la semana
{lección}
"""

        ses_dir = self._vault / "Sesiones"
        ses_dir.mkdir(parents=True, exist_ok=True)
        ruta = ses_dir / f"resumen-semana-{hoy_s}.md"
        ruta.write_text(contenido, encoding="utf-8")
        logger.info(f"ATLASProfesor: resumen semanal guardado → {ruta}")

    # ── observaciones continuas ───────────────────────────────────────────────

    def registrar_observacion_vela(self, ts: str, precio: float,
                                    senal: str, confianza: float,
                                    contexto: dict) -> None:
        """Añade una línea al diario de observaciones de cada vela, sin operación."""
        if not self._activo:
            return
        try:
            carpeta = self._vault / "Observaciones"
            carpeta.mkdir(parents=True, exist_ok=True)
            fecha = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            archivo = carpeta / f"{fecha}.md"

            if not archivo.exists():
                archivo.write_text(
                    f"# Observaciones {fecha}\n\n"
                    "| Hora UTC | NQ | Señal | Conf | Régimen | Sesión | Vol | Tendencia |\n"
                    "|----------|---:|:-----:|-----:|:--------|:-------|----:|:----------|\n",
                    encoding="utf-8",
                )

            hora    = datetime.now(timezone.utc).strftime("%H:%M")
            regimen = contexto.get("regimen", "?")
            sesion  = contexto.get("sesion", "?")
            vol     = float(contexto.get("volumen_relativo", 1.0))
            tend    = contexto.get("tendencia_consenso") or contexto.get("tendencia_1h", "?")

            linea = (
                f"| {hora} | {precio:,.2f} | {senal} | {confianza:.0%}"
                f" | {regimen} | {sesion} | {vol:.1f}x | {tend} |\n"
            )
            with archivo.open("a", encoding="utf-8") as f:
                f.write(linea)
        except Exception as exc:
            logger.warning("[ATLASProfesor] registrar_observacion_vela: %s", exc)
