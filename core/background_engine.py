"""Motor ATLAS — corre en segundo plano, analiza el mercado cada minuto."""

import json
import logging
import sys
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))

from apscheduler.schedulers.blocking import BlockingScheduler

from agents.prediction_agent import PredictionAgent
from agents.risk_agent import RiskAgent
from agents.signal_agent import SignalAgent
from agents.technical_agent import TechnicalAgent
from core.notifier import notify_signal, notify_trade_closed
from core.telegram_notifier import (
    alertar_check_trades_bloqueado,
    alertar_circuit_breaker,
    alertar_drawdown_maximo,
    alertar_trade_abierto,
    alertar_trade_cerrado,
)
from data.db import (
    actualizar_heartbeat,
    actualizar_stop_trade,
    apex_shadow_recalcular,
    cerrar_trade_autonomo,
    connect,
    contar_trades_autonomos_hoy,
    crear_tablas,
    drawdown_autonomo_hoy,
    etiquetar_contrafactuales,
    etiquetar_postmortem,
    insertar_senal_contrafactual,
    insertar_vela,
    log_actividad,
    obtener_trades_autonomos_abiertos,
    racha_perdidas_consecutivas,
)
from data.yfinance_loader import (
    cargar_dataframe,
    precio_actual_nq,
    set_ib_connector,
    yf_download_seguro,
)

logger = logging.getLogger("ATLAS")

# Silenciar el ruido de "cancelMktData" de ib_insync — no aporta señal y dificulta
# detectar problemas reales en el log (BUG-6, contexto-para-claude.md §16)
logging.getLogger("ib_insync.ib").setLevel(logging.CRITICAL)

MAX_OPS_DIA = 3
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"


def _next_sunday_13utc() -> datetime:
    """Próximo domingo a las 13:00 UTC. Si hoy es domingo y aún estamos
    dentro de la ventana de gracia (< 14:00 UTC), devuelve hoy mismo
    para que el job se dispare en el arranque."""
    now = datetime.now(UTC)
    days_until_sun = (6 - now.weekday()) % 7
    if days_until_sun == 0 and now.hour >= 14:
        days_until_sun = 7
    target = now + timedelta(days=days_until_sun)
    return target.replace(hour=13, minute=0, second=0, microsecond=0)


def _hay_registro_dia(tabla: str, columna: str, fecha: str) -> bool:
    """True si `tabla` ya tiene una fila cuya `columna` empieza por `fecha`
    (YYYY-MM-DD). Ante error responde True para no disparar un job de más."""
    try:
        with connect() as conn:
            fila = conn.execute(
                f"SELECT 1 FROM {tabla} WHERE {columna} LIKE ? LIMIT 1",
                (fecha + "%",),
            ).fetchone()
        return fila is not None
    except Exception:
        return True


def _catch_up_diario(hour: int, minute: int, ya_corrio: bool) -> dict:
    """kwargs extra para add_job de un job cron diario: si su hora de hoy ya
    pasó y aún no corrió, dispararlo ~2 min tras el arranque. misfire_grace_time
    solo cubre al scheduler vivo pero ocupado; un proceso caído a la hora del
    cron pierde el día entero (market_sentiment acumuló 5 lecturas en 20 días
    por huecos de uptime a las 08:50 UTC)."""
    now = datetime.now(UTC)
    if ya_corrio or now < now.replace(hour=hour, minute=minute, second=0, microsecond=0):
        return {}
    return {"next_run_time": now + timedelta(minutes=2)}


def _leer_max_drawdown() -> float:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        capital = float(cfg.get("trading", {}).get("capital_inicial", 10000))
        pct = float(cfg.get("sistema", {}).get("max_drawdown_dia", 0.03))
        return capital * pct
    except Exception:
        return 300.0


def _es_modo_aprendizaje() -> bool:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        return cfg.get("sistema", {}).get("modo_actual", "aprendizaje") == "aprendizaje"
    except Exception:
        return False


# ── Guardia de flat (cierre forzado pre-cierre diario y fin de semana) ────────
# Requisito de CUALQUIER cuenta fondeada (Apex/Tradeify/MFFU exigen flat antes
# de ~17:00 ET y antes del fin de semana). Ver docs/roadmap_apex.md.
_ET = ZoneInfo("America/New_York")  # maneja EDT/EST automáticamente


def _parse_hhmm(s, default=(16, 55)) -> tuple[int, int]:
    try:
        h, m = str(s).split(":")
        return int(h), int(m)
    except Exception:
        return default


def _leer_flat_guard() -> dict:
    """Lee config flat_guard y resuelve si el flat DIARIO aplica según el modo.
    El flat de FIN DE SEMANA se aplica siempre que flat_guard.activo (mantener
    posiciones el finde no es válido en ninguna firma ni produce datos limpios)."""
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"activo": False}
    fg = cfg.get("flat_guard", {}) or {}
    if not fg.get("activo", False):
        return {"activo": False}
    modo = cfg.get("sistema", {}).get("modo_actual", "aprendizaje")
    modo_cfg = (cfg.get("modos", {}) or {}).get(modo, {}) or {}
    overnight = bool(modo_cfg.get("overnight", True))
    return {
        "activo": True,
        # Flat diario: explícito por config, o automático si el modo no permite overnight
        "flat_diario": bool(fg.get("flat_diario", False)) or not overnight,
        "hora_flat_et": str(fg.get("hora_flat_et", "16:55")),
        "hora_flat_viernes_et": str(fg.get("hora_flat_viernes_et", "16:45")),
        "buffer_no_entrada_min": int(fg.get("buffer_no_entrada_min", 15)),
    }


def _leer_apex_shadow() -> dict:
    """Config de la Etapa 2 en modo sombra (mide riesgo Apex sin imponer)."""
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        sh = cfg.get("apex_shadow", {}) or {}
    except Exception:
        return {"activo": False}
    if not sh.get("activo", False):
        return {"activo": False}
    return {
        "activo": True,
        "cuenta": float(sh.get("cuenta", 50000)),
        "trailing": float(sh.get("trailing_drawdown", 2000)),
        "dll": float(sh.get("daily_loss_limit", 1000)),
        "lock_buffer": float(sh.get("lock_buffer", 100)),
        "consistencia_pct": float(sh.get("consistencia_pct", 0.30)),
    }


def _estado_flat(now_et: datetime | None = None) -> dict:
    """Devuelve {'cerrar': bool, 'bloquear': bool, 'motivo': str} según la hora ET.
    - cerrar:   hay que cerrar TODAS las posiciones abiertas ya.
    - bloquear: no abrir nuevas entradas (ventana pre-flat / flat / fin de semana).
    Sesión de futuros NQ: domingo 18:00 ET → viernes 17:00 ET, con pausa diaria
    17:00–18:00 ET."""
    fg = _leer_flat_guard()
    if not fg.get("activo"):
        return {"cerrar": False, "bloquear": False, "motivo": ""}
    now = now_et or datetime.now(_ET)
    wd = now.weekday()  # 0=lun … 4=vie, 5=sáb, 6=dom
    minutos = now.hour * 60 + now.minute

    # Mercado cerrado: sábado completo y domingo antes de las 18:00 ET
    if wd == 5 or (wd == 6 and minutos < 18 * 60):
        return {"cerrar": True, "bloquear": True, "motivo": "fin de semana (mercado cerrado)"}

    es_viernes = wd == 4
    if es_viernes:
        hh, mm = _parse_hhmm(fg["hora_flat_viernes_et"])
        motivo_base, aplica = "flat de fin de semana (viernes)", True
    else:
        hh, mm = _parse_hhmm(fg["hora_flat_et"])
        motivo_base, aplica = "flat diario", fg["flat_diario"]

    if not aplica:
        return {"cerrar": False, "bloquear": False, "motivo": ""}

    flat_min = hh * 60 + mm
    if minutos >= flat_min:
        return {
            "cerrar": True,
            "bloquear": True,
            "motivo": f"{motivo_base} (>= {hh:02d}:{mm:02d} ET)",
        }
    if minutos >= flat_min - fg["buffer_no_entrada_min"]:
        return {
            "cerrar": False,
            "bloquear": True,
            "motivo": (
                f"ventana pre-flat ({fg['buffer_no_entrada_min']}min antes de {hh:02d}:{mm:02d} ET)"
            ),
        }
    return {"cerrar": False, "bloquear": False, "motivo": ""}


MAX_DRAWDOWN_DIA = _leer_max_drawdown()
TICKER = "NQ=F"
INTERVAL_DATOS = "1h"
N_VELAS = 400


def _ahora() -> str:
    return datetime.now(UTC).isoformat()


def _minutos_desde(fecha_iso: str) -> int:
    """Minutos transcurridos desde `fecha_iso` (ISO 8601, UTC) hasta ahora."""
    try:
        inicio = datetime.fromisoformat(fecha_iso)
        if inicio.tzinfo is None:
            inicio = inicio.replace(tzinfo=UTC)
        return max(0, int((datetime.now(UTC) - inicio).total_seconds() / 60))
    except Exception:
        return 0


def _leer_confianza_minima() -> float:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text())
        return float(cfg.get("sistema", {}).get("confianza_minima", 0.55))
    except Exception:
        return 0.55


def _flatten(df):
    import pandas as pd

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


class BackgroundEngine:
    def __init__(self):
        crear_tablas()
        self._scheduler = BlockingScheduler(timezone="UTC")
        self._agentes = self._cargar_agentes()
        self._ultima_vela_ts: str | None = None
        self._contra_ciclos: dict = {}  # trade_id → ciclos consecutivos con señal contraria
        self._trailing_nivel: dict = {}  # trade_id → nivel pts usado al abrir
        self._trailing_max: dict = {}  # trade_id → max ganancia en pts alcanzada
        self._dia_alerta_drawdown: str | None = None  # fecha (YYYY-MM-DD) ya alertada — evita spam
        self._reentrenamiento_ejecutado: bool = False
        self._ultimo_precio: float | None = None
        self._precio_freeze_count: int = 0
        self._ultima_vela_1h_ts: str | None = None
        # cooldown post ObsidianContexto: (estrategia, direccion) → {hasta, precio_cierre}
        self._cooldown_obsidian: dict = {}
        self._check_trades_lock = threading.Lock()
        self._check_trades_corriendo = False
        self._check_trades_alerta_enviada = False
        # Cierres de posición espejo IB pendientes. ib_insync no es thread-safe
        # (regresión 2026-06-11: llamarlo desde el hilo de check_open_trades
        # corrompía la conexión y colgaba run_cycle), así que los hilos de
        # cierre solo ENCOLAN aquí y run_cycle — el mismo contexto que ya
        # coloca órdenes de apertura sin problemas — las ejecuta.
        self._ib_cierres_pendientes: deque = deque()
        self._ib = None  # IBConnector activo (None si broker=simulado o IB no disponible)
        self._broker_tipo = "simulado"  # tipo configurado; lo fija _inicializar_ib
        self._inicializar_ib()
        logger.info("BackgroundEngine iniciado.")

    # ── Conexión IB Gateway (opcional) ───────────────────────────────────────

    def _inicializar_ib(self):
        """Conecta al broker configurado (broker.tipo) vía la factory broker-agnóstica.
        Si el tipo es "simulado"/desconocido o la conexión falla, ATLAS corre con
        precio por yfinance y fills simulados."""
        try:
            cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
            broker_cfg = cfg.get("broker", {})
            self._broker_tipo = broker_cfg.get("tipo", "simulado")
            from core.broker_base import crear_broker

            broker = crear_broker(broker_cfg)
            if broker is None:
                return  # modo simulado: sin conector de broker
            if broker.conectar():
                self._ib = broker
                set_ib_connector(broker)
                logger.info(
                    "Broker '%s' conectado — precio y órdenes via broker", broker_cfg.get("tipo")
                )
            else:
                logger.warning("Broker no disponible — usando yfinance")
        except Exception as exc:
            logger.warning("_inicializar_ib: %s — usando yfinance", exc)

    def _reconectar_ib(self) -> None:
        """Desconecta el IBConnector actual y lo reconecta en hilo separado.
        No bloquea el ciclo — el cambio es visible a partir del siguiente ciclo."""

        def _intento():
            try:
                if self._ib is not None:
                    try:
                        self._ib.desconectar()
                    except Exception:
                        pass
                    self._ib = None
                self._inicializar_ib()
                if self._ib is not None and self._ib.conectado:
                    logger.info("[FREEZE] IB reconectado — precio se actualizará próximo ciclo")
                    self._precio_freeze_count = 0
                else:
                    logger.warning("[FREEZE] IB reconexión falló — yfinance como fallback")
            except Exception as exc:
                logger.error("[FREEZE] _reconectar_ib: %s", exc)

        threading.Thread(target=_intento, daemon=True, name="IB-reconect").start()

    # ── Cierres espejo IB encolados ───────────────────────────────────────────

    def _encolar_cierre_ib(self, trade_id: int, direccion: str):
        """Pide cerrar la posición espejo IB de un trade ya cerrado en DB.
        Seguro de llamar desde cualquier hilo; la orden real la coloca
        run_cycle vía _procesar_cierres_ib."""
        if self._ib is not None:
            self._ib_cierres_pendientes.append({"trade_id": trade_id, "direccion": direccion})

    def _procesar_cierres_ib(self):
        """Ejecuta los cierres espejo pendientes. Solo debe llamarse desde
        run_cycle (scheduler), nunca desde los hilos de check_open_trades."""
        if not self._ib_cierres_pendientes:
            return
        if not (self._ib and self._ib.conectado):
            descartados = [p["trade_id"] for p in self._ib_cierres_pendientes]
            self._ib_cierres_pendientes.clear()
            logger.warning("Cierres espejo IB descartados (IB desconectado): ops %s", descartados)
            return
        while self._ib_cierres_pendientes:
            try:
                pedido = self._ib_cierres_pendientes.popleft()
            except IndexError:
                break
            trade_id = pedido["trade_id"]
            direccion = pedido["direccion"]
            try:
                posiciones = self._ib.obtener_posiciones()
                pos_mnq = next(
                    (p for p in posiciones if str(p.get("simbolo", "")).startswith("MNQ")), None
                )
                signo_esperado = 1 if direccion == "BUY" else -1
                if not pos_mnq or pos_mnq["cantidad"] * signo_esperado <= 0:
                    logger.info(
                        "Cierre espejo IB op #%d: sin posición %s que cerrar (posición actual: %s)",
                        trade_id,
                        direccion,
                        pos_mnq["cantidad"] if pos_mnq else 0,
                    )
                    continue
                inversa = "SELL" if direccion == "BUY" else "BUY"
                cantidad = min(abs(int(pos_mnq["cantidad"])), 1)
                order_id = self._ib.colocar_orden(inversa, cantidad=cantidad)
                if order_id:
                    logger.info(
                        "Cierre espejo IB op #%d: orden %s %d colocada (orderId=%s)",
                        trade_id,
                        inversa,
                        cantidad,
                        order_id,
                    )
                else:
                    logger.warning(
                        "Cierre espejo IB op #%d: colocar_orden no retornó orderId", trade_id
                    )
            except Exception as exc:
                logger.error("Cierre espejo IB op #%d falló: %s", trade_id, exc)

    # ── Carga de agentes ──────────────────────────────────────────────────────

    def _cargar_agentes(self) -> dict:
        agentes = {
            "tech": TechnicalAgent(),
            "pred": PredictionAgent(),
            "risk": RiskAgent(),
            "signal": SignalAgent(),
        }
        log_actividad("INIT", "ATLAS", "Agentes cargados correctamente.")
        return agentes

    # ── Actualización de velas 1h ─────────────────────────────────────────────

    def actualizar_velas_1h(self):
        """Descarga las últimas velas 1h usando period='5d' para capturar el día en curso."""
        try:
            df = yf_download_seguro(TICKER, timeout=15, period="5d", interval="1h", progress=False)
            if df is None or df.empty:
                logger.warning("actualizar_velas_1h: yfinance devolvió datos vacíos.")
                return
            df = _flatten(df)
            nuevas = 0
            with connect() as conn:
                for ts, row in df.iterrows():
                    ts_str = str(ts)
                    existe = conn.execute(
                        "SELECT 1 FROM market_data WHERE timestamp=? AND interval='1h'", (ts_str,)
                    ).fetchone()
                    if not existe:
                        conn.execute(
                            "INSERT OR IGNORE INTO market_data "
                            "(timestamp, open, high, low, close, volume, interval) "
                            "VALUES (?, ?, ?, ?, ?, ?, '1h')",
                            (
                                ts_str,
                                float(row["Open"]),
                                float(row["High"]),
                                float(row["Low"]),
                                float(row["Close"]),
                                float(row["Volume"]),
                            ),
                        )
                        nuevas += 1
                ultima = conn.execute(
                    "SELECT MAX(timestamp) FROM market_data WHERE interval='1h'"
                ).fetchone()[0]
            ts_log = datetime.now().strftime("%H:%M")
            logger.info(f"[{ts_log}] Velas 1h actualizadas: última = {ultima} | nuevas={nuevas}")
            if nuevas > 0 and ultima != self._ultima_vela_1h_ts:
                self._ultima_vela_1h_ts = ultima
                # Aprendizaje online del LSTM desactivado (2026-06-11): el loss
                # de estas actualizaciones venia siendo >0.69 (peor que azar) y
                # las predicciones convergian hacia ~0.71 alcista de forma casi
                # constante, sin aportar señal real. El modelo se actualiza solo
                # via reentrenamiento champion/challenger (con validacion).
        except Exception as exc:
            logger.error(f"actualizar_velas_1h error: {exc}")

    # ── Ciclo principal ───────────────────────────────────────────────────────

    def run_cycle(self):
        try:
            # Cierres espejo IB encolados por check_open_trades/check_stops_basico
            # — se ejecutan aquí porque ib_insync solo es seguro en este contexto.
            self._procesar_cierres_ib()

            df_raw = yf_download_seguro(
                TICKER, timeout=10, period="1d", interval="1m", progress=False
            )

            precio_actual = None
            ts = None
            es_nueva = False  # sin vela 1m nueva por defecto (p.ej. fallback IB)

            if df_raw is not None and not df_raw.empty:
                df_raw = _flatten(df_raw)
                ultima_fila = df_raw.iloc[-1].copy()
                ultima_fila.name = df_raw.index[-1]
                ts = str(ultima_fila.name)

                precio_actual = float(ultima_fila["Close"])

                # Detectar vela nueva
                es_nueva = ts != self._ultima_vela_ts
                if es_nueva:
                    insertar_vela(ultima_fila, interval="1m")
                    self._ultima_vela_ts = ts
                    logger.info(f"Vela nueva | NQ: {precio_actual:,.2f} | {ts}")
                else:
                    logger.debug(f"Vela ya vista: {ts}")
            else:
                # yfinance sin datos (caida/roll de contrato de futuros) — usar
                # el precio de IB si esta conectado en vez de perder el ciclo
                # completo. Sin vela 1m nueva que insertar, pero el analisis
                # sigue corriendo sobre las velas 1h ya guardadas en SQLite.
                _p_ib = precio_actual_nq()
                if _p_ib is None:
                    logger.warning("run_cycle: sin datos de yfinance ni IB.")
                    log_actividad("WARN", "ATLAS", "Sin datos de yfinance ni IB en este ciclo.")
                    try:
                        actualizar_heartbeat(
                            precio=self._ultimo_precio or 0.0,
                            timestamp_vela="sin_datos",
                            estado="SIN_DATOS",
                        )
                    except Exception:
                        pass
                    return
                precio_actual = _p_ib
                logger.warning(
                    "run_cycle: sin datos 1m de yfinance, usando precio IB (%.2f)", precio_actual
                )

            # Cargar historial — preferir 1h si tiene menos de 90 min de antigüedad
            df = cargar_dataframe(N_VELAS, interval="1h")
            now_utc = datetime.now(UTC)
            usar_1m = False
            antiguedad_min = None

            if df.empty:
                usar_1m = True
            else:
                ultima_1h_dt = df.index[-1].to_pydatetime()
                antiguedad_min = (now_utc - ultima_1h_dt).total_seconds() / 60
                if antiguedad_min > 90:
                    usar_1m = True

            if usar_1m:
                df_1m = cargar_dataframe(N_VELAS, interval="1m")
                if len(df_1m) >= 60:
                    df = df_1m
                    razon = (
                        f"{antiguedad_min:.0f} min de antigüedad"
                        if antiguedad_min is not None
                        else "sin datos 1h"
                    )
                    logger.info(f"run_cycle: usando velas 1m ({razon})")

            if len(df) < 60:
                log_actividad("WARN", "ATLAS", f"Pocas velas en DB: {len(df)}")
                return

            if ts is None:
                ts = str(df.index[-1])

            # Precio final: IB si está conectado (más actualizado), yfinance como fallback
            _p_ib = precio_actual_nq()
            if _p_ib:
                precio_actual = _p_ib

            # Detectar precio congelado (IB data freeze / yfinance colgado)
            if self._ultimo_precio is not None and abs(precio_actual - self._ultimo_precio) < 0.01:
                self._precio_freeze_count += 1
            else:
                self._precio_freeze_count = 0
            self._ultimo_precio = precio_actual

            if self._precio_freeze_count > 0:
                _utc_now = datetime.now(UTC)
                _et_min = (_utc_now.hour * 60 + _utc_now.minute - 240) % 1440  # EDT=UTC-4
                _nocturno = 1080 <= _et_min <= 1410  # 18:00-23:30 ET
                _mercado = 570 <= _et_min <= 960  # 09:30-16:00 ET
                if self._precio_freeze_count == 10 and not _nocturno:
                    logger.warning(
                        "PRECIO CONGELADO: NQ=%.2f sin cambio por %d ciclos consecutivos",
                        precio_actual,
                        self._precio_freeze_count,
                    )
                    log_actividad(
                        "WARN",
                        "ATLAS",
                        f"Precio NQ congelado en {precio_actual:,.2f} — "
                        f"{self._precio_freeze_count} ciclos sin cambio",
                    )
                if self._precio_freeze_count >= 20 and _mercado:
                    if self._precio_freeze_count == 20:
                        logger.error(
                            "PRECIO CONGELADO %d ciclos en horario de mercado — "
                            "reconectando IB y suspendiendo operaciones",
                            self._precio_freeze_count,
                        )
                        log_actividad(
                            "ERROR",
                            "ATLAS",
                            f"Precio congelado {self._precio_freeze_count} ciclos "
                            f"en horario de mercado — reconectando IB",
                        )
                        self._reconectar_ib()
                    else:
                        logger.warning(
                            "Precio aún congelado (%d ciclos) — operaciones suspendidas",
                            self._precio_freeze_count,
                        )
                    return

            resultados = {}
            for clave, agente in [
                ("tech", self._agentes["tech"]),
                ("pred", self._agentes["pred"]),
                ("risk", self._agentes["risk"]),
            ]:
                try:
                    resultados[clave] = agente.analizar(df)
                except Exception as exc:
                    resultados[clave] = {"error": str(exc)}
                    logger.error(f"Agente {clave} error: {exc}")

            try:
                resultados["signal"] = self._agentes["signal"].analizar(df)
            except Exception as exc:
                resultados["signal"] = {"error": str(exc)}
                logger.error(f"SignalAgent error: {exc}")

            # Evaluar semáforo
            sig_out = resultados.get("signal", {})
            senal = sig_out.get("senal", "HOLD")
            confianza = float(sig_out.get("confianza", 0.0))
            # Sin estrategia que haya votado la dirección, la entrada viene del
            # camino técnico+predictivo — etiquetarla así, no con una estrategia
            # espuria (ver fix de atribución en SignalAgent).
            estrategia = sig_out.get("estrategia_lider") or "TECH+PRED"

            umbral = float(sig_out.get("umbral_usado", _leer_confianza_minima()))
            entra = senal in ("BUY", "SELL") and confianza >= umbral
            razon_bloqueo = None

            # Verificar operación abierta ANTES de loguear "ENTRANDO"
            if entra:
                abiertos_previos = obtener_trades_autonomos_abiertos()
                if abiertos_previos:
                    tid_abierto = abiertos_previos[0][0]
                    dir_abierta = abiertos_previos[0][1]
                    if dir_abierta != senal:
                        razon_bloqueo = (
                            f"operación {dir_abierta} activa (#{tid_abierto}), no abrir {senal}"
                        )
                    else:
                        razon_bloqueo = f"ya hay operación {dir_abierta} activa (#{tid_abierto})"
                    entra = False

            sufijo = " | ENTRANDO" if entra else ""
            log_actividad(
                "CICLO",
                "ATLAS",
                f"Vela {ts} | NQ: {precio_actual:,.2f} | Señal: {senal} {confianza:.0%}",
                {"senal": senal, "confianza": confianza, "precio": precio_actual},
            )
            tend_1h_log = sig_out.get("tendencia_1h", "")
            tend_cons_log = sig_out.get("tendencia_consenso", "")
            tend_suffix = ""
            if tend_1h_log and tend_1h_log != "NEUTRAL":
                if (senal == "BUY" and tend_1h_log == "BAJISTA") or (
                    senal == "SELL" and tend_1h_log == "ALCISTA"
                ):
                    tend_suffix = f" | Tend1h: {tend_1h_log} ← alerta"
                elif tend_cons_log not in ("", "NEUTRAL", "MIXTO"):
                    tend_suffix = f" | Tend: {tend_cons_log}"
            logger.info(
                f"Ciclo: NQ {precio_actual:,.2f} | {senal} {confianza:.0%} / {umbral:.0%} umbral{sufijo}{tend_suffix}"
            )

            # Señal contrafactual: registrar todo candidato BUY/SELL (operado
            # o no) con su contexto — se etiqueta después con el precio a
            # 15/30/60 min para entrenar el meta-modelo sin abrir trades.
            cand_orig = sig_out.get("candidato_original")
            if cand_orig in ("BUY", "SELL"):
                try:
                    insertar_senal_contrafactual(
                        candidato=cand_orig,
                        senal_final=senal,
                        bloqueado_por=sig_out.get("bloqueado_por"),
                        confianza=confianza,
                        umbral=umbral,
                        precio=precio_actual,
                        contexto={
                            "votos": sig_out.get("votos", {}),
                            "consenso": sig_out.get("consenso", 0),
                            "regimen": sig_out.get("regimen_actual"),
                            "momento_sesion": sig_out.get("momento_sesion"),
                            "tendencia_1m": sig_out.get("tendencia_1m"),
                            "tendencia_15m": sig_out.get("tendencia_15m"),
                            "tendencia_1h": sig_out.get("tendencia_1h"),
                            "tendencia_fuerza": sig_out.get("tendencia_fuerza"),
                            "volumen_relativo": sig_out.get("volumen_relativo"),
                            "presion_bajista": sig_out.get("presion_bajista"),
                            "desglose_confianza": sig_out.get("desglose_confianza"),
                        },
                    )
                except Exception as exc:
                    logger.debug("insertar_senal_contrafactual: %s", exc)

            if not entra:
                ts_eval = datetime.now().strftime("%H:%M")
                if razon_bloqueo:
                    razon = razon_bloqueo
                elif senal not in ("BUY", "SELL"):
                    razon = f"señal es {senal} — sin dirección candidata definida"
                else:
                    razon = f"confianza {confianza:.0%} < umbral {umbral:.0%}"
                logger.info(
                    f"[{ts_eval}] Evaluando entrada: Señal: {senal} | "
                    f"Confianza: {confianza:.0%} | Umbral: {umbral:.0%} → HOLD  "
                    f"Razón: {razon}"
                )

            # Heartbeat — registrar que el motor está vivo (+ estado de IB para el watchdog)
            try:
                estado_ib = "OK"
                if self._ib is not None:
                    estado_ib = "IB_OK" if self._ib.conectado else "IB_DESCONECTADO"
                actualizar_heartbeat(precio=precio_actual, timestamp_vela=ts, estado=estado_ib)
                timestamp_hb = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                logger.debug("[HEARTBEAT] Actualizado: %s", timestamp_hb)
            except Exception as exc:
                logger.warning(f"heartbeat error: {exc}")

            # Decisión de trade autónomo
            if entra:
                self.auto_trade(
                    senal, confianza, estrategia, precio_actual, resultados.get("risk", {}), sig_out
                )

            # Aprendizaje continuo — registrar estado del mercado en cada vela nueva
            if es_nueva:
                self._aprender_de_vela(ts, precio_actual, senal, confianza, sig_out)

        except Exception as exc:
            logger.error(f"run_cycle excepción: {exc}", exc_info=True)
            log_actividad("ERROR", "ATLAS", f"run_cycle falló: {exc}")

    # ── Trade autónomo ────────────────────────────────────────────────────────

    def auto_trade(
        self,
        senal: str,
        confianza: float,
        estrategia: str,
        precio: float,
        risk_out: dict,
        signal_out: dict,
    ):
        ts_eval = datetime.now().strftime("%H:%M")
        umbral = float(signal_out.get("umbral_usado", _leer_confianza_minima()))

        # Guardia de flat: no abrir nuevas entradas dentro de la ventana pre-cierre
        # diario / fin de semana (no tiene sentido abrir algo que el flat cerrará
        # en minutos). Requisito de cuenta fondeada — ver docs/roadmap_apex.md.
        flat = _estado_flat()
        if flat["bloquear"]:
            logger.info("[%s] Entrada bloqueada por flat-guard: %s", ts_eval, flat["motivo"])
            return

        # Circuit breaker: pausar 2h si hay 3+ losses consecutivos. La racha
        # se lee de la DB en cada evaluación — así cuenta TODOS los caminos
        # de cierre (incluido el Guardia de 20s, que antes no sumaba) y
        # sobrevive a los reinicios del watchdog (el contador en memoria se
        # perdía; ver gap #59-64 del 2026-06-11: 6 losses sin pausa).
        try:
            racha, ultima_fc = racha_perdidas_consecutivas()
        except Exception as exc:
            logger.warning("auto_trade: racha_perdidas_consecutivas: %s", exc)
            racha, ultima_fc = 0, None
        if racha >= 3 and ultima_fc:
            mins_desde_loss = _minutos_desde(ultima_fc)
            if mins_desde_loss < 120:
                logger.info(
                    "[%s] Circuit breaker activo — %d losses consecutivos. "
                    "Pausa: %d min restantes.",
                    ts_eval,
                    racha,
                    120 - mins_desde_loss,
                )
                # Dedupe PERSISTENTE de la alerta Telegram (clave: fecha del
                # último loss, registrada en activity_log) — un flag en
                # memoria se resetea con cada reinicio del watchdog y
                # reenviaba la misma alerta una vez por reinicio.
                try:
                    with connect() as conn:
                        ya_alertado = conn.execute(
                            "SELECT 1 FROM activity_log "
                            "WHERE tipo='CIRCUIT_BREAKER' AND datos_json LIKE ? "
                            "LIMIT 1",
                            (f"%{ultima_fc}%",),
                        ).fetchone()
                    if not ya_alertado:
                        hasta = datetime.now(UTC) + timedelta(minutes=120 - mins_desde_loss)
                        logger.warning(
                            "CIRCUIT BREAKER: %d losses consecutivos — pausando "
                            "nuevas entradas hasta %s UTC",
                            racha,
                            hasta.strftime("%H:%M"),
                        )
                        log_actividad(
                            "CIRCUIT_BREAKER",
                            "ATLAS",
                            f"{racha} losses consecutivos — pausa hasta "
                            f"{hasta.strftime('%H:%M')} UTC",
                            {"ultima_fc": ultima_fc, "racha": racha},
                        )
                        alertar_circuit_breaker(racha, hasta.strftime("%H:%M"))
                except Exception as exc:
                    logger.warning("Telegram alertar_circuit_breaker: %s", exc)
                return

        # Cooldown post ObsidianContexto: bloquea misma estrategia+dirección
        # hasta que pasen 15 min O el precio se mueva >25 pts desde el cierre
        clave_cd = (estrategia, senal)
        if clave_cd in self._cooldown_obsidian:
            cd = self._cooldown_obsidian[clave_cd]
            ahora_cd = datetime.now(UTC)
            tiempo_ok = ahora_cd >= cd["hasta"]
            precio_ok = abs(precio - cd["precio_cierre"]) > 25
            if tiempo_ok or precio_ok:
                del self._cooldown_obsidian[clave_cd]
                logger.info(
                    "Cooldown ObsidianContexto liberado: %s %s (tiempo=%s, movimiento=%.1f pts)",
                    estrategia,
                    senal,
                    tiempo_ok,
                    abs(precio - cd["precio_cierre"]),
                )
            else:
                mins_resta = int((cd["hasta"] - ahora_cd).total_seconds() / 60)
                mvmt = abs(precio - cd["precio_cierre"])
                logger.info(
                    "[%s] Cooldown ObsidianContexto activo: %s %s — "
                    "%d min restantes, movimiento %.1f/25 pts",
                    ts_eval,
                    estrategia,
                    senal,
                    mins_resta,
                    mvmt,
                )
                return

        # Verificar operación abierta
        abiertos = obtener_trades_autonomos_abiertos()
        if abiertos:
            trade_id_abierto = abiertos[0][0]
            logger.info(
                f"[{ts_eval}] Evaluando entrada: Señal: {senal} | "
                f"Confianza: {confianza:.0%} | Umbral: {umbral:.0%} → NO ENTRA  "
                f"Razón: ya hay operación abierta (#{trade_id_abierto})"
            )
            return

        # Cooldown contra-tendencia: si el último trade autónomo cerró en
        # pérdida, era contra_tendencia_1h y va en la misma dirección hace
        # <30 min, no reabrir igual — corta el reciclado de stop-outs
        # (patrón #59-64 del 2026-06-11: 6 SELL idénticos en 17 min).
        try:
            with connect() as conn:
                ultimo = conn.execute(
                    "SELECT direccion, pnl, fecha_cierre, contexto_mercado "
                    "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
                    "ORDER BY fecha_cierre DESC LIMIT 1"
                ).fetchone()
            if ultimo and ultimo[0] == senal and (ultimo[1] or 0) < 0:
                _ctx_u = json.loads(ultimo[3]) if ultimo[3] else {}
                if _ctx_u.get("contra_tendencia_1h"):
                    mins_cierre = _minutos_desde(ultimo[2])
                    if mins_cierre < 30:
                        logger.info(
                            "[%s] Cooldown contra-tendencia: último %s cerró en "
                            "pérdida hace %d min (contra_tendencia_1h) — "
                            "esperando 30 min antes de reabrir misma dirección",
                            ts_eval,
                            senal,
                            mins_cierre,
                        )
                        return
        except Exception as exc:
            logger.debug("auto_trade cooldown contra-tendencia: %s", exc)

        # Verificar límites del día (saltados en modo aprendizaje)
        if _es_modo_aprendizaje():
            logger.debug("[Aprendizaje] Sin restricciones de ops/drawdown activas")
        else:
            ops_hoy = contar_trades_autonomos_hoy()
            max_ops = int(
                yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
                .get("sistema", {})
                .get("max_ops_dia", MAX_OPS_DIA)
            )
            if ops_hoy >= max_ops:
                logger.info(
                    f"[{ts_eval}] Evaluando entrada: Señal: {senal} | "
                    f"Confianza: {confianza:.0%} | Umbral: {umbral:.0%} → NO ENTRA  "
                    f"Razón: límite diario alcanzado ({ops_hoy}/{max_ops} ops)"
                )
                return

            dd = drawdown_autonomo_hoy(precio)  # incluye PnL flotante
            if dd <= -MAX_DRAWDOWN_DIA:
                logger.info(
                    f"[{ts_eval}] Evaluando entrada: Señal: {senal} | "
                    f"Confianza: {confianza:.0%} | Umbral: {umbral:.0%} → NO ENTRA  "
                    f"Razón: drawdown máximo alcanzado (${dd:.2f} / límite ${MAX_DRAWDOWN_DIA:.0f})"
                )
                hoy = datetime.now(UTC).strftime("%Y-%m-%d")
                if self._dia_alerta_drawdown != hoy:
                    self._dia_alerta_drawdown = hoy
                    alertar_drawdown_maximo(dd, MAX_DRAWDOWN_DIA)
                return

        # Calcular stop y take desde el precio real de entrada + ATR por dirección
        if "atr" not in risk_out:
            logger.error("auto_trade: RiskAgent no proporcionó ATR — abortando apertura.")
            return
        atr = float(risk_out["atr"])
        tamano = float(risk_out.get("tamano_posicion", 1))

        # Ajuste de tamaño por régimen de mercado (RegimeAgent.ajuste_tamanio,
        # ej. 0.5 en TENDENCIA_ALCISTA_FUERTE / ALTA_VOLATILIDAD según backtest extendido)
        ajuste_regimen = float(signal_out.get("ajuste_tamanio", 1.0))
        if ajuste_regimen != 1.0:
            tamano_ajustado = max(1, round(tamano * ajuste_regimen))
            if tamano_ajustado != tamano:
                logger.info(
                    "auto_trade: tamaño ajustado por régimen %s: %.0f -> %.0f (factor %.2f)",
                    signal_out.get("regimen_actual"),
                    tamano,
                    tamano_ajustado,
                    ajuste_regimen,
                )
            tamano = tamano_ajustado

        # Entrada contra la tendencia 1h ya alertada (mismo criterio que el
        # sufijo "← alerta" del log de Ciclo) — se guarda para que
        # check_open_trades corte pérdidas más rápido en estas operaciones,
        # ya que el riesgo de Auto-CambioTendencia era conocido al entrar.
        tend_1h_entrada = signal_out.get("tendencia_1h", "")
        contra_tendencia_1h = (senal == "BUY" and tend_1h_entrada == "BAJISTA") or (
            senal == "SELL" and tend_1h_entrada == "ALCISTA"
        )

        # Stop más ajustado (1.0xATR en vez de 1.5xATR) si la entrada ya va
        # contra la tendencia 1h — limita la pérdida máxima conocida desde
        # el inicio en estas operaciones de mayor riesgo.
        # Take a 1.5xATR: el take anterior (3xATR) no se alcanzó ni una vez
        # en 63 operaciones cerradas — todas las ganadoras salían por cierres
        # inteligentes mucho antes, mientras el stop completo sí se ejecutaba.
        mult_stop = 1.0 if contra_tendencia_1h else 1.5
        if senal == "BUY":
            stop_loss = round(precio - mult_stop * atr, 2)
            take_profit = round(precio + 1.5 * atr, 2)
        else:  # SELL
            stop_loss = round(precio + mult_stop * atr, 2)
            take_profit = round(precio - 1.5 * atr, 2)

        # Antigüedad de la última vela 1h en DB (para etiquetar qué tan
        # "fresca" estaba la tendencia 1h usada en esta entrada)
        antiguedad_vela_1h_min = None
        try:
            with connect() as conn:
                row_1h = conn.execute(
                    "SELECT timestamp FROM market_data WHERE interval='1h' "
                    "ORDER BY timestamp DESC LIMIT 1"
                ).fetchone()
            if row_1h:
                antiguedad_vela_1h_min = _minutos_desde(row_1h[0])
        except Exception as exc:
            logger.debug("auto_trade: antiguedad vela 1h: %s", exc)

        ts = _ahora()
        contexto = json.dumps(
            {
                "votos": signal_out.get("votos", {}),
                "consenso": signal_out.get("consenso", 0),
                "confianza": confianza,
                "contra_tendencia_1h": contra_tendencia_1h,
                # Régimen/sesión/day_type al abrir: sin esto los 63 primeros trades
                # quedaron con régimen "desconocido" y la atribución por régimen
                # (la variable más discriminante del backtest 2019-2026) era
                # imposible en vivo.
                "regimen": signal_out.get("regimen_actual"),
                "momento_sesion": signal_out.get("momento_sesion"),
                "day_type": signal_out.get("day_type"),
                "tendencia_1m": signal_out.get("tendencia_1m", "NEUTRAL"),
                "tendencia_15m": signal_out.get("tendencia_15m", "NEUTRAL"),
                "tendencia_fuerza": signal_out.get("tendencia_fuerza", 0.0),
                "antiguedad_vela_1h_min": antiguedad_vela_1h_min,
            }
        )
        razon = signal_out.get("explicacion", "")

        # Insertar trade autónomo
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO trades "
                "(fecha_apertura, direccion, precio_entrada, tamano, stop, take, "
                " simulado, autonoma, estrategia_principal, contexto_mercado, razon_entrada) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?)",
                (ts, senal, precio, tamano, stop_loss, take_profit, estrategia, contexto, razon),
            )
            trade_id = cur.lastrowid

        # Colocar orden en IB paper si está disponible
        if self._ib and self._ib.conectado:
            try:
                order_id = self._ib.colocar_orden(senal, cantidad=1)
                if order_id:
                    fill = None
                    for _ in range(8):  # hasta ~8s — el commissionReport puede tardar
                        time.sleep(1)
                        fill = self._ib.verificar_fill(order_id)
                        if fill:
                            break
                    if fill:
                        with connect() as conn:
                            conn.execute(
                                "UPDATE trades SET precio_entrada=? WHERE id=?",
                                (fill["precio_fill"], trade_id),
                            )
                        logger.info(
                            "IB fill: %s @ %.2f comision=$%.2f (op #%d)",
                            senal,
                            fill["precio_fill"],
                            fill["comision"],
                            trade_id,
                        )
                    else:
                        logger.warning("IB orden #%d sin fill confirmado en 8s", order_id)
            except Exception as exc:
                logger.error("IB colocar_orden: %s", exc)

        # Registrar nivel de trailing experimental para esta op
        try:
            from core.trailing_experimentador import TrailingExperimentador

            nivel_exp = TrailingExperimentador().get_nivel_actual()
            self._trailing_nivel[trade_id] = nivel_exp
            self._trailing_max[trade_id] = 0.0
            logger.info("Trailing experimental: usando %d pts (op #%d)", nivel_exp, trade_id)
        except Exception as exc:
            logger.debug("TrailingExperimentador al abrir: %s", exc)

        msg = (
            f"Op #{trade_id} abierta | {senal} {confianza:.0%} | "
            f"{estrategia} | Precio: {precio:,.2f}"
        )
        logger.info(msg)
        log_actividad(
            "TRADE_OPEN", estrategia, msg, {"trade_id": trade_id, "senal": senal, "precio": precio}
        )

        # El profesor evalúa la decisión del motor AQUÍ, con el plan original:
        # trades.stop muta después (break-even/trailing) y el barrido de respaldo
        # (_ejecutar_profesor_atlas) lo vería ya movido.
        try:
            from core.profesor_tiempo_real import ProfesorTiempoReal

            ProfesorTiempoReal().registrar_decision_atlas(
                trade_id, ts, senal, precio, stop_loss, take_profit, razon, json.loads(contexto)
            )
        except Exception as exc:
            logger.debug("profesor registrar_decision_atlas: %s", exc)

        notify_signal(senal, confianza, estrategia, precio, stop_loss)
        try:
            alertar_trade_abierto(
                trade_id,
                senal,
                confianza,
                estrategia,
                precio,
                stop_loss,
                take_profit,
                razon=razon,
                regimen=signal_out.get("regimen_actual", "?"),
                tamano=tamano,
            )
        except Exception as exc:
            logger.warning("Telegram alertar_trade_abierto falló: %s", exc)

        # Guardar snapshot de agentes
        with connect() as conn:
            snap_json = json.dumps(
                {
                    "senal": senal,
                    "confianza": confianza,
                    "estrategia": estrategia,
                }
            )
            cur2 = conn.execute(
                "INSERT INTO agent_snapshots (timestamp, outputs_json) VALUES (?, ?)",
                (ts, snap_json),
            )
            snap_id = cur2.lastrowid
            conn.execute("UPDATE trades SET snapshot_id=? WHERE id=?", (snap_id, trade_id))

    # ── Señal actual del SignalAgent ──────────────────────────────────────────

    def _leer_ultima_senal(self) -> tuple[str, float]:
        try:
            with connect() as conn:
                row = conn.execute(
                    "SELECT output_json FROM agent_outputs "
                    "WHERE agent_name='SignalAgent' ORDER BY timestamp DESC LIMIT 1"
                ).fetchone()
            if row:
                out = json.loads(row[0])
                return out.get("senal", "HOLD"), float(out.get("confianza", 0.0))
        except Exception:
            pass
        return "HOLD", 0.0

    def _leer_regimen_actual(self) -> str | None:
        try:
            with connect() as conn:
                row = conn.execute(
                    "SELECT output_json FROM agent_outputs "
                    "WHERE agent_name='RegimeAgent' ORDER BY timestamp DESC LIMIT 1"
                ).fetchone()
            if row:
                return json.loads(row[0]).get("regimen")
        except Exception:
            pass
        return None

    # ── Verificar trades abiertos ─────────────────────────────────────────────

    def check_open_trades(self):
        """Wrapper con timeout duro: lanza _check_open_trades_impl en un hilo
        y no espera más de CHECK_TRADES_TIMEOUT_S.

        El 2026-06-09 una sola ejecución de check_open_trades se quedó
        colgada ~9 horas (probablemente en una llamada de red/IB sin
        timeout dentro de un sub-agente), dejando una posición abierta sin
        vigilancia: el precio corrió 300pts más allá del stop antes de que
        el siguiente ciclo lograra cerrarla (-971 pts). max_instances=1
        bloqueaba todas las ejecuciones siguientes mientras tanto.

        Si el hilo no termina a tiempo, se loggea/alerta y se libera el
        slot del scheduler para el siguiente ciclo (1 min). El hilo colgado
        queda como daemon huérfano — no ideal, pero preferible a dejar
        posiciones sin monitorear indefinidamente.
        """
        if self._check_trades_corriendo:
            logger.warning(
                "check_open_trades: ejecución previa aún corriendo (colgada) — omitiendo este ciclo"
            )
            return

        CHECK_TRADES_TIMEOUT_S = 45
        self._check_trades_corriendo = True
        resultado_ok = [False]

        def _runner():
            try:
                self._check_open_trades_impl()
                resultado_ok[0] = True
            finally:
                with self._check_trades_lock:
                    self._check_trades_corriendo = False

        t = threading.Thread(target=_runner, daemon=True, name="check-open-trades")
        t.start()
        t.join(timeout=CHECK_TRADES_TIMEOUT_S)

        if t.is_alive():
            logger.error(
                "check_open_trades: BLOQUEADO >%ds — liberando ciclo, "
                "posiciones abiertas sin vigilar",
                CHECK_TRADES_TIMEOUT_S,
            )
            if not self._check_trades_alerta_enviada:
                try:
                    alertar_check_trades_bloqueado(CHECK_TRADES_TIMEOUT_S)
                except Exception as exc:
                    logger.warning("Telegram alertar_check_trades_bloqueado falló: %s", exc)
                self._check_trades_alerta_enviada = True
            # No tocamos self._check_trades_corriendo aquí: lo limpiará _runner
            # cuando (si) el hilo colgado termine eventualmente.
        else:
            self._check_trades_alerta_enviada = False

    def _reconciliar_trades_al_arranque(self):
        """Cierra al NIVEL TEÓRICO cualquier posición abierta cuyo take/stop se
        cruzó mientras el motor estuvo caído.

        El Guardia normal (check_stops_basico) cierra al precio ACTUAL. Si el
        motor estuvo apagado mientras el precio se fugaba del bracket (p. ej. un
        fin de semana sin monitoreo), al reiniciar el Guardia embolsaría todo el
        movimiento como windfall/desastre — exactamente lo que pasó con el trade
        #76 (+809pts sobre el take). Esta reconciliación reproduce las velas
        históricas desde la apertura y cierra en el take/stop que se tocó
        primero, con slippage 0 — el resultado que la operación habría tenido si
        el motor no se hubiera caído.
        """
        try:
            abiertos = obtener_trades_autonomos_abiertos()
            if not abiertos:
                return
            for row in abiertos:
                (
                    trade_id,
                    direccion,
                    precio_entrada,
                    stop,
                    take,
                    estrategia,
                    fecha_apertura,
                    _ctx,
                    tamano,
                ) = row
                try:
                    self._reconciliar_un_trade(
                        trade_id,
                        direccion,
                        float(precio_entrada),
                        float(stop),
                        float(take),
                        estrategia,
                        fecha_apertura,
                        tamano,
                    )
                except Exception as exc:
                    logger.warning("Reconciliación trade #%s falló: %s", trade_id, exc)
        except Exception as exc:
            logger.error("reconciliar_trades_al_arranque error: %s", exc, exc_info=True)

    def _reconciliar_un_trade(
        self, trade_id, direccion, precio_entrada, stop, take, estrategia, fecha_apertura, tamano
    ):
        # Apertura a datetime UTC
        try:
            ts_apertura = datetime.fromisoformat(str(fecha_apertura))
            if ts_apertura.tzinfo is None:
                ts_apertura = ts_apertura.replace(tzinfo=UTC)
            ts_apertura = ts_apertura.astimezone(UTC)
        except Exception:
            return

        # Velas desde la apertura: 1m si las hay, si no 1h
        with connect() as conn:
            velas = conn.execute(
                "SELECT timestamp, high, low FROM market_data "
                "WHERE interval='1m' ORDER BY timestamp ASC"
            ).fetchall()
            usado = "1m"
            if not velas:
                velas = conn.execute(
                    "SELECT timestamp, high, low FROM market_data "
                    "WHERE interval='1h' ORDER BY timestamp ASC"
                ).fetchall()
                usado = "1h"

        for ts_raw, high, low in velas:
            try:
                ts = datetime.fromisoformat(str(ts_raw).replace(" ", "T", 1))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                ts = ts.astimezone(UTC)
            except Exception:
                continue
            if ts <= ts_apertura:
                continue
            high = float(high)
            low = float(low)

            nivel = None
            # Conservador: dentro de una vela evaluamos primero el lado adverso
            # (stop) — no podemos saber el orden intrabar y no debemos inflar PnL.
            if direccion == "BUY":
                if low <= stop:
                    nivel, precio_salida = "stop", stop
                elif high >= take:
                    nivel, precio_salida = "take", take
            else:  # SELL
                if high >= stop:
                    nivel, precio_salida = "stop", stop
                elif low <= take:
                    nivel, precio_salida = "take", take
            if nivel is None:
                continue

            valor_punto = (
                self.VALOR_PUNTO_MNQ * float(tamano or 1)
                if hasattr(self, "VALOR_PUNTO_MNQ")
                else 2.0 * float(tamano or 1)
            )
            if direccion == "BUY":
                pnl = (precio_salida - precio_entrada) * valor_punto
            else:
                pnl = (precio_entrada - precio_salida) * valor_punto
            motivo = "WIN" if pnl > 0 else "LOSS"
            razon = (
                f"[Reconciliación arranque] {nivel} cruzado a las "
                f"{ts.strftime('%Y-%m-%d %H:%M UTC')} (vela {usado}) "
                f"mientras el motor estaba caído — cerrado al nivel teórico"
            )
            cerrar_trade_autonomo(trade_id, precio_salida, pnl, motivo, razon, slippage_pts=0.0)
            try:
                self._encolar_cierre_ib(trade_id, direccion)
            except Exception:
                pass
            logger.warning(
                "[RECONCILIACIÓN] Trade #%s %s cerrado al %s teórico %.2f "
                "(cruzado %s mientras motor caído) | PnL %+.2f",
                trade_id,
                direccion,
                nivel,
                precio_salida,
                ts.strftime("%Y-%m-%d %H:%M"),
                pnl,
            )
            log_actividad(
                "TRADE_CLOSE",
                estrategia or "ATLAS",
                f"[Reconciliación] Op #{trade_id} cerrada al {nivel} teórico | "
                f"{motivo} | PnL: {pnl:+.2f}",
                {"trade_id": trade_id, "pnl": pnl, "motivo": motivo, "reconciliado": True},
            )
            return  # cerrado; siguiente trade

    def cerrar_todo_por_flat(self, motivo: str):
        """Cierra TODAS las posiciones autónomas abiertas al precio actual.
        Lo dispara la guardia de flat antes del cierre diario / fin de semana —
        requisito de cualquier cuenta fondeada (ver docs/roadmap_apex.md)."""
        try:
            abiertos = obtener_trades_autonomos_abiertos()
            if not abiertos:
                return
            precio_actual = precio_actual_nq()
            if precio_actual is None:
                logger.warning(
                    "[FLAT] %s: sin precio para cerrar %d posición(es) "
                    "— se reintenta en el próximo ciclo",
                    motivo,
                    len(abiertos),
                )
                return
            ts = datetime.now().strftime("%H:%M:%S")
            for row in abiertos:
                (
                    trade_id,
                    direccion,
                    precio_entrada,
                    stop,
                    take,
                    estrategia,
                    fecha_apertura,
                    _ctx,
                    tamano,
                ) = row
                precio_entrada = float(precio_entrada)
                valor_punto = 2.0 * float(tamano or 1)  # MNQ ~$2/punto/contrato
                pnl = (
                    (precio_actual - precio_entrada)
                    if direccion == "BUY"
                    else (precio_entrada - precio_actual)
                ) * valor_punto
                mot = "WIN" if pnl > 0 else "LOSS"
                razon = f"[FLAT] Cierre forzado por {motivo} @ {precio_actual:,.2f}"
                cerrar_trade_autonomo(trade_id, precio_actual, pnl, mot, razon, slippage_pts=0.0)
                self._encolar_cierre_ib(trade_id, direccion)
                logger.warning(
                    "[%s] [FLAT] Trade #%s %s cerrado por %s | "
                    "Entrada %.2f | Actual %.2f | PnL %+.2f",
                    ts,
                    trade_id,
                    direccion,
                    motivo,
                    precio_entrada,
                    precio_actual,
                    pnl,
                )
                log_actividad(
                    "TRADE_CLOSE",
                    estrategia or "ATLAS",
                    f"[FLAT] Op #{trade_id} cerrada ({motivo}) | {mot} | PnL: {pnl:+.2f}",
                    {"trade_id": trade_id, "pnl": pnl, "motivo": mot, "flat": True},
                )
                notify_trade_closed(pnl, mot, trade_id, estrategia or "")
                try:
                    alertar_trade_cerrado(
                        trade_id,
                        direccion,
                        mot,
                        estrategia or "",
                        precio_entrada,
                        precio_actual,
                        pnl,
                        razon_cierre=razon,
                        duracion_min=_minutos_desde(fecha_apertura),
                    )
                except Exception as exc:
                    logger.warning("Telegram alertar_trade_cerrado (flat) falló: %s", exc)
        except Exception as exc:
            logger.error("cerrar_todo_por_flat error: %s", exc, exc_info=True)

    def check_stops_basico(self):
        """Guardia mínima de stop/take — corre cada 20s, independiente del
        check_open_trades extendido.

        check_open_trades hace análisis "inteligente" (tendencia, correlación,
        volumen, Obsidian, señal contraria, trailing) llamando a varios
        sub-agentes que pueden colgarse (ver nota en check_open_trades).
        Esta guardia solo usa primitivas acotadas — lectura de DB
        (timeout=30s) y precio cacheado/yfinance con timeout — para
        garantizar que ninguna posición corra más allá de su stop/take
        configurado, pase lo que pase con el resto del motor.

        También aplica la guardia de FLAT (cierre forzado antes del cierre
        diario / fin de semana) con resolución de 20s — así el flat se cumple
        aunque un cron fallara y sobrevive a los reinicios del watchdog.
        """
        try:
            flat = _estado_flat()
            if flat["cerrar"]:
                self.cerrar_todo_por_flat(flat["motivo"])
                return

            abiertos = obtener_trades_autonomos_abiertos()
            if not abiertos:
                return

            precio_actual = precio_actual_nq()
            if precio_actual is None:
                return
            ts_check = datetime.now().strftime("%H:%M:%S")

            for row in abiertos:
                (
                    trade_id,
                    direccion,
                    precio_entrada,
                    stop,
                    take,
                    estrategia,
                    fecha_apertura,
                    _ctx,
                    tamano,
                ) = row
                precio_entrada = float(precio_entrada)
                stop = float(stop)
                take = float(take)
                valor_punto = 2.0 * float(tamano or 1)  # MNQ ~$2/punto/contrato

                if direccion == "BUY":
                    pnl = (precio_actual - precio_entrada) * valor_punto
                    cerrar = precio_actual >= take or precio_actual <= stop
                    nivel_alcanzado = "take" if precio_actual >= take else "stop"
                else:  # SELL
                    pnl = (precio_entrada - precio_actual) * valor_punto
                    cerrar = precio_actual <= take or precio_actual >= stop
                    nivel_alcanzado = "take" if precio_actual <= take else "stop"

                if not cerrar:
                    continue

                # El motivo refleja el RESULTADO, no el nivel: con break-even/
                # trailing un stop puede saltar por encima de la entrada y la
                # op gana — etiquetarla LOSS contaminaba las stats de
                # estrategia que ATLASProfesor escribe en la Wiki.
                motivo = "WIN" if pnl > 0 else "LOSS"

                # Slippage: pts adversos entre el nivel teórico que disparó el
                # cierre y el precio real de salida (positivo = peor que el nivel)
                nivel_teorico = take if nivel_alcanzado == "take" else stop
                slippage = (
                    (nivel_teorico - precio_actual)
                    if direccion == "BUY"
                    else (precio_actual - nivel_teorico)
                )

                razon_cierre = (
                    f"[Guardia] Precio {precio_actual:,.2f} alcanzó {nivel_alcanzado} ({motivo})"
                )
                cerrar_trade_autonomo(
                    trade_id,
                    precio_actual,
                    pnl,
                    motivo,
                    razon_cierre,
                    slippage_pts=round(slippage, 2),
                )
                self._encolar_cierre_ib(trade_id, direccion)
                logger.warning(
                    "[%s] [GUARDIA] Trade #%s %s cerrado por stop/take básico "
                    "| Entrada: %.2f | Stop: %.2f | Take: %.2f | Actual: %.2f "
                    "| PnL: %+.2f",
                    ts_check,
                    trade_id,
                    direccion,
                    precio_entrada,
                    stop,
                    take,
                    precio_actual,
                    pnl,
                )
                log_actividad(
                    "TRADE_CLOSE",
                    estrategia or "ATLAS",
                    f"[Guardia] Op #{trade_id} cerrada | {motivo} | PnL: {pnl:+.2f}",
                    {"trade_id": trade_id, "pnl": pnl, "motivo": motivo},
                )
                notify_trade_closed(pnl, motivo, trade_id, estrategia or "")
                try:
                    alertar_trade_cerrado(
                        trade_id,
                        direccion,
                        motivo,
                        estrategia or "",
                        precio_entrada,
                        precio_actual,
                        pnl,
                        razon_cierre=razon_cierre,
                        duracion_min=_minutos_desde(fecha_apertura),
                    )
                except Exception as exc:
                    logger.warning("Telegram alertar_trade_cerrado falló: %s", exc)
        except Exception as exc:
            logger.error(f"check_stops_basico error: {exc}", exc_info=True)

    def _check_open_trades_impl(self):
        try:
            abiertos = obtener_trades_autonomos_abiertos()
            if not abiertos:
                self._contra_ciclos.clear()
                return

            # Limpiar IDs que ya no están abiertos y leer señal actual
            abiertos_ids = {row[0] for row in abiertos}
            self._contra_ciclos = {
                k: v for k, v in self._contra_ciclos.items() if k in abiertos_ids
            }
            senal_actual, conf_actual = self._leer_ultima_senal()

            precio_actual = precio_actual_nq()
            if precio_actual is None:
                logger.warning("check_open_trades: sin precio disponible, omitiendo ciclo.")
                return
            ts_check = datetime.now().strftime("%H:%M")

            try:
                from agents.tendencia_agent import TendenciaAgent

                tendencia_check = TendenciaAgent().analizar()
            except Exception as exc:
                logger.debug("TendenciaAgent check_open_trades: %s", exc)
                tendencia_check = {"tendencia_1h": "NEUTRAL"}

            try:
                from agents.correlacion_agent import CorrelacionAgent

                correlacion_check = CorrelacionAgent().analizar()
            except Exception as exc:
                logger.debug("CorrelacionAgent check_open_trades: %s", exc)
                correlacion_check = {"presion_bajista": 0, "alerta_macro": False}

            try:
                from agents.volumen_agent import VolumenAgent

                volumen_check = VolumenAgent().analizar()
            except Exception as exc:
                logger.debug("VolumenAgent check_open_trades: %s", exc)
                volumen_check = {"no_comprar": False, "volumen_relativo": 1.0}

            # Margen del stop dinámico contra-tendencia: 8pts mínimo, ampliado
            # al ruido real (0.5×ATR de 15m). Un stop fijo de 8pts en MNQ con
            # alta volatilidad queda dentro del ruido de 1 minuto — stop-out
            # casi garantizado (patrón #59-64 del 2026-06-11).
            margen_stop_ct = 8.0
            try:
                import pandas as pd

                with connect() as conn:
                    rows_1m = conn.execute(
                        "SELECT timestamp, high, low, close FROM market_data "
                        "WHERE interval='1m' ORDER BY timestamp DESC LIMIT 240"
                    ).fetchall()
                if len(rows_1m) >= 30:
                    df1m = pd.DataFrame(rows_1m[::-1], columns=["ts", "high", "low", "close"])
                    df1m.index = pd.to_datetime(df1m.pop("ts"))
                    df15 = (
                        df1m.resample("15min")
                        .agg({"high": "max", "low": "min", "close": "last"})
                        .dropna()
                    )
                    prev_close = df15["close"].shift(1)
                    tr = pd.concat(
                        [
                            df15["high"] - df15["low"],
                            (df15["high"] - prev_close).abs(),
                            (df15["low"] - prev_close).abs(),
                        ],
                        axis=1,
                    ).max(axis=1)
                    atr15 = float(tr.ewm(span=14, adjust=False).mean().iloc[-1])
                    if atr15 > 0:
                        margen_stop_ct = max(8.0, round(0.5 * atr15, 2))
            except Exception as exc:
                logger.debug("ATR15m margen stop contra-tendencia: %s", exc)

            for row in abiertos:
                (
                    trade_id,
                    direccion,
                    precio_entrada,
                    stop,
                    take,
                    estrategia,
                    fecha_apertura,
                    contexto_raw,
                    tamano,
                ) = row
                precio_entrada = float(precio_entrada)
                stop = float(stop)
                take = float(take)
                valor_punto = 2.0 * float(tamano or 1)  # MNQ ~$2/punto/contrato

                contra_tendencia_1h = False
                if contexto_raw:
                    try:
                        contra_tendencia_1h = bool(
                            json.loads(contexto_raw).get("contra_tendencia_1h", False)
                        )
                    except Exception:
                        pass

                # Si la entrada ya iba contra Tend1h y la tendencia actual lo
                # confirma, ajustamos el stop a 8pts de la entrada (si es más
                # ajustado que el actual). check_stops_basico corre cada 20s
                # y lo capturará más rápido que este ciclo de 60s — evita el
                # tipo de gap que vimos en el trade #50 (-43.5pts en un solo
                # ciclo de 60s).
                if contra_tendencia_1h:
                    tend_1h_now = tendencia_check.get("tendencia_1h", "NEUTRAL")
                    adverso = (direccion == "BUY" and tend_1h_now == "BAJISTA") or (
                        direccion == "SELL" and tend_1h_now == "ALCISTA"
                    )
                    if adverso:
                        if direccion == "BUY":
                            nuevo_stop = round(precio_entrada - margen_stop_ct, 2)
                            if nuevo_stop > stop:
                                actualizar_stop_trade(trade_id, nuevo_stop)
                                logger.info(
                                    "[%s] Trade #%s BUY: stop ajustado a %.2f "
                                    "(%.1fpts, contra-tendencia confirmada)",
                                    ts_check,
                                    trade_id,
                                    nuevo_stop,
                                    margen_stop_ct,
                                )
                                stop = nuevo_stop
                        else:
                            nuevo_stop = round(precio_entrada + margen_stop_ct, 2)
                            if nuevo_stop < stop:
                                actualizar_stop_trade(trade_id, nuevo_stop)
                                logger.info(
                                    "[%s] Trade #%s SELL: stop ajustado a %.2f "
                                    "(%.1fpts, contra-tendencia confirmada)",
                                    ts_check,
                                    trade_id,
                                    nuevo_stop,
                                    margen_stop_ct,
                                )
                                stop = nuevo_stop

                if direccion == "BUY":
                    pnl = (precio_actual - precio_entrada) * valor_punto
                    cerrar = precio_actual >= take or precio_actual <= stop
                    nivel_alcanzado = "take" if precio_actual >= take else "stop"
                    condicion = (
                        f"precio {precio_actual:,.2f} >= take {take:,.2f} o <= stop {stop:,.2f}"
                    )
                else:  # SELL
                    pnl = (precio_entrada - precio_actual) * valor_punto
                    cerrar = precio_actual <= take or precio_actual >= stop
                    nivel_alcanzado = "take" if precio_actual <= take else "stop"
                    condicion = (
                        f"precio {precio_actual:,.2f} <= take {take:,.2f} o >= stop {stop:,.2f}"
                    )

                # Motivo = RESULTADO (no el nivel): un stop movido a break-even
                # o trailing puede cerrar en positivo — etiquetarlo LOSS
                # contaminaba las stats de estrategia de la Wiki.
                motivo = "WIN" if pnl > 0 else "LOSS"
                razon_cierre = f"Precio {precio_actual:,.2f} alcanzó {nivel_alcanzado} ({motivo})"

                # Trailing stop — umbral desde experimentador
                umbral_trailing = self._trailing_nivel.get(trade_id, 100)
                if not cerrar:
                    if direccion == "BUY":
                        ganancia_pts = precio_actual - precio_entrada
                        # Actualizar max ganancia para el experimentador
                        if ganancia_pts > 0:
                            self._trailing_max[trade_id] = max(
                                self._trailing_max.get(trade_id, 0.0), ganancia_pts
                            )
                        if ganancia_pts >= umbral_trailing:
                            nuevo_stop = round(precio_entrada + ganancia_pts * 0.5, 2)
                            if nuevo_stop > stop:
                                with connect() as conn:
                                    conn.execute(
                                        "UPDATE trades SET stop=? WHERE id=?",
                                        (nuevo_stop, trade_id),
                                    )
                                stop = nuevo_stop
                                logger.info(
                                    f"[{ts_check}] Trade #{trade_id} BUY: "
                                    f"trailing stop movido a {nuevo_stop:,.2f} "
                                    f"(ganancia {ganancia_pts:.0f} pts)"
                                )
                    else:  # SELL
                        ganancia_pts = precio_entrada - precio_actual
                        if ganancia_pts > 0:
                            self._trailing_max[trade_id] = max(
                                self._trailing_max.get(trade_id, 0.0), ganancia_pts
                            )
                        if ganancia_pts >= umbral_trailing:
                            nuevo_stop = round(precio_entrada - ganancia_pts * 0.5, 2)
                            if nuevo_stop < stop:
                                with connect() as conn:
                                    conn.execute(
                                        "UPDATE trades SET stop=? WHERE id=?",
                                        (nuevo_stop, trade_id),
                                    )
                                stop = nuevo_stop
                                logger.info(
                                    f"[{ts_check}] Trade #{trade_id} SELL: "
                                    f"trailing stop movido a {nuevo_stop:,.2f} "
                                    f"(ganancia {ganancia_pts:.0f} pts)"
                                )

                # Break-even: con +25 pts a favor, el stop se mueve al precio
                # de entrada. El trailing de arriba arranca en el nivel
                # experimental (100-150 pts) que casi nunca se alcanza; sin
                # esto, operaciones que llegaron a ir ganando terminaban en el
                # stop completo de 1.5xATR (media -$179 en las 14 LOSS).
                if not cerrar and ganancia_pts >= 25:
                    if direccion == "BUY" and stop < precio_entrada:
                        actualizar_stop_trade(trade_id, precio_entrada)
                        stop = precio_entrada
                        logger.info(
                            "[%s] Trade #%s BUY: stop a break-even %.2f (+%.0f pts a favor)",
                            ts_check,
                            trade_id,
                            precio_entrada,
                            ganancia_pts,
                        )
                    elif direccion == "SELL" and stop > precio_entrada:
                        actualizar_stop_trade(trade_id, precio_entrada)
                        stop = precio_entrada
                        logger.info(
                            "[%s] Trade #%s SELL: stop a break-even %.2f (+%.0f pts a favor)",
                            ts_check,
                            trade_id,
                            precio_entrada,
                            ganancia_pts,
                        )

                # Cierre inteligente por contexto Obsidian (|resultado| > 15 pts)
                # Antes solo cortaba ganadoras tempranas; ahora también corta
                # perdedoras temprano cuando el contexto confirma que la operación
                # va mal — evita que corran hasta el stop completo (ver bug
                # "ratio avg_loss/avg_win invertido" del análisis 2026-06-08).
                if not cerrar and abs(ganancia_pts) > 15:
                    try:
                        from core.obsidian_consultor import ObsidianConsultor

                        regimen_db = self._leer_regimen_actual()
                        if regimen_db:
                            ctx = ObsidianConsultor().contexto_regimen(regimen_db)
                            est_up = (estrategia or "").upper()
                            # Comparación EXACTA — "in" causaba falsos positivos:
                            # "EMA" es subcadena de "SUPPLYDEMAND" ("...D-EMA-ND"),
                            # así que cualquier régimen que listara "EMA" como
                            # estrategia que falla cerraba también posiciones de
                            # SupplyDemand (que en ese mismo régimen suele estar
                            # listada como estrategia que SÍ funciona).
                            if est_up in [s.upper() for s in ctx["fallan"]]:
                                cerrar = True
                                motivo = "Auto-ObsidianContexto"
                                razon_cierre = (
                                    f"Obsidian: régimen {regimen_db} "
                                    f"históricamente adverso para {estrategia}"
                                )
                                logger.info(
                                    "[%s] Trade #%s %s: Obsidian recomienda cerrar"
                                    " — régimen %s adverso para %s "
                                    "(resultado %+.0f pts)",
                                    ts_check,
                                    trade_id,
                                    direccion,
                                    regimen_db,
                                    estrategia,
                                    ganancia_pts,
                                )
                    except Exception as exc:
                        logger.debug("ObsidianConsultor check_open_trades: %s", exc)

                # Cierre por cambio de tendencia 1h: 15 pts normalmente, pero
                # si la entrada ya iba contra Tend1h al abrir
                # (contra_tendencia_1h) y está perdiendo, cortar antes (8 pts)
                # — el riesgo ya era conocido al entrar.
                umbral_cambio_tendencia = 15
                if not cerrar and contra_tendencia_1h and ganancia_pts < 0:
                    umbral_cambio_tendencia = 8
                if not cerrar and abs(ganancia_pts) > umbral_cambio_tendencia:
                    tend_1h = tendencia_check.get("tendencia_1h", "NEUTRAL")
                    if (direccion == "BUY" and tend_1h == "BAJISTA") or (
                        direccion == "SELL" and tend_1h == "ALCISTA"
                    ):
                        cerrar = True
                        motivo = "Auto-CambioTendencia"
                        razon_cierre = (
                            f"Tendencia 1h {tend_1h} con resultado {ganancia_pts:+.0f} pts"
                        )
                        logger.info(
                            "[%s] Trade #%s %s: tendencia 1h %s — cerrando con resultado %+.0f pts",
                            ts_check,
                            trade_id,
                            direccion,
                            tend_1h,
                            ganancia_pts,
                        )

                # Cierre por presión macro bajista (BUY, |resultado| > 15 pts)
                if not cerrar and abs(ganancia_pts) > 15 and direccion == "BUY":
                    if correlacion_check.get("presion_bajista", 0) >= 3:
                        cerrar = True
                        motivo = "Auto-AlertaMacro"
                        razon_cierre = (
                            f"Presión macro bajista {correlacion_check['presion_bajista']}/4 "
                            f"SP500 {correlacion_check.get('sp500_cambio', 0):+.1f}% "
                            f"con resultado {ganancia_pts:+.0f} pts"
                        )
                        logger.info(
                            "[%s] Trade #%s %s: cierre por presión macro bajista "
                            "(%d/4) — resultado %+.0f pts",
                            ts_check,
                            trade_id,
                            direccion,
                            correlacion_check["presion_bajista"],
                            ganancia_pts,
                        )

                # Cierre por volumen bajista (BUY, |resultado| > 15 pts)
                if not cerrar and abs(ganancia_pts) > 15 and direccion == "BUY":
                    if volumen_check.get("no_comprar"):
                        cerrar = True
                        motivo = "Auto-VolumenBajista"
                        _vr = volumen_check.get("volumen_relativo", 0)
                        razon_cierre = (
                            f"Volumen confirma bajista (x{_vr:.1f}) "
                            f"con resultado {ganancia_pts:+.0f} pts"
                        )
                        logger.info(
                            "[%s] Trade #%s %s: volumen confirma bajista "
                            "(x%.1f) — cerrando con resultado %+.0f pts",
                            ts_check,
                            trade_id,
                            direccion,
                            _vr,
                            ganancia_pts,
                        )

                # Cierre por señal contraria (solo si stop/take no se activó)
                if not cerrar:
                    es_contraria = (
                        direccion == "SELL" and senal_actual == "BUY" and conf_actual > 0.5
                    ) or (direccion == "BUY" and senal_actual == "SELL" and conf_actual > 0.5)
                    if es_contraria:
                        self._contra_ciclos[trade_id] = self._contra_ciclos.get(trade_id, 0) + 1
                        n = self._contra_ciclos[trade_id]
                        logger.info(
                            f"[{ts_check}] Trade #{trade_id} {direccion}: "
                            f"señal contraria {senal_actual} {conf_actual:.0%} "
                            f"({n}/3 ciclos consecutivos)"
                        )
                        if n >= 3:
                            cerrar = True
                            motivo = "Auto-SenalContraria"
                            razon_cierre = (
                                f"Señal contraria {senal_actual} {conf_actual:.0%} "
                                f"por {n} ciclos consecutivos"
                            )
                            self._contra_ciclos.pop(trade_id, None)
                    else:
                        if trade_id in self._contra_ciclos:
                            logger.info(
                                f"[{ts_check}] Trade #{trade_id}: "
                                f"contador señal contraria reseteado"
                            )
                        self._contra_ciclos.pop(trade_id, None)

                logger.info(
                    f"[{ts_check}] Trade #{trade_id} {direccion} | "
                    f"Entrada: {precio_entrada:,.2f} | Stop: {stop:,.2f} | "
                    f"Take: {take:,.2f} | Actual: {precio_actual:,.2f} | "
                    f"PnL latente: {pnl:+.2f} | "
                    f"{'→ CERRANDO' if cerrar else '→ sigue abierto'} ({condicion})"
                )

                if cerrar:
                    # Slippage solo aplica a cierres por nivel (stop/take);
                    # los cierres inteligentes (Auto-*) no tienen nivel teórico.
                    slippage = None
                    if motivo in ("WIN", "LOSS"):
                        nivel_teorico = take if nivel_alcanzado == "take" else stop
                        slippage = round(
                            (nivel_teorico - precio_actual)
                            if direccion == "BUY"
                            else (precio_actual - nivel_teorico),
                            2,
                        )
                    cerrar_trade_autonomo(
                        trade_id, precio_actual, pnl, motivo, razon_cierre, slippage_pts=slippage
                    )

                    # ib_insync no es thread-safe — desde este hilo solo se
                    # ENCOLA el cierre espejo; run_cycle lo ejecuta en su
                    # propio contexto (ver _procesar_cierres_ib). Llamar a
                    # self._ib.* aquí directamente corrompía la conexión
                    # (bug 2026-06-11 tarde).
                    self._encolar_cierre_ib(trade_id, direccion)

                    msg = f"Op #{trade_id} cerrada | {motivo} | PnL: {pnl:+.2f} | {estrategia}"
                    logger.info(msg)

                    if motivo == "Auto-ObsidianContexto":
                        clave = (estrategia, direccion)
                        self._cooldown_obsidian[clave] = {
                            "hasta": datetime.now(UTC) + timedelta(minutes=15),
                            "precio_cierre": precio_actual,
                        }
                        logger.info(
                            "Cooldown ObsidianContexto: %s %s bloqueado 15min "
                            "o hasta movimiento >25pts desde %.2f",
                            estrategia,
                            direccion,
                            precio_actual,
                        )
                    log_actividad(
                        "TRADE_CLOSE",
                        estrategia or "ATLAS",
                        msg,
                        {"trade_id": trade_id, "pnl": pnl, "motivo": motivo},
                    )
                    notify_trade_closed(pnl, motivo, trade_id, estrategia or "")
                    try:
                        alertar_trade_cerrado(
                            trade_id,
                            direccion,
                            motivo,
                            estrategia or "",
                            precio_entrada,
                            precio_actual,
                            pnl,
                            razon_cierre=razon_cierre,
                            duracion_min=_minutos_desde(fecha_apertura),
                        )
                    except Exception as exc:
                        logger.warning("Telegram alertar_trade_cerrado falló: %s", exc)
                    self.update_models_incrementally(motivo, pnl, direccion)

                    # Circuit breaker: la racha de losses ahora se lee de DB
                    # en auto_trade (racha_perdidas_consecutivas) — cubre
                    # también los cierres del Guardia y sobrevive reinicios.

                    # Registrar resultado en el experimentador
                    try:
                        from core.trailing_experimentador import TrailingExperimentador

                        exp = TrailingExperimentador()
                        nivel_usado = self._trailing_nivel.pop(trade_id, 100)
                        max_ganancia = self._trailing_max.pop(trade_id, 0.0)
                        exp.registrar_resultado(trade_id, nivel_usado, pnl, max_ganancia)
                        exp.siguiente_nivel()
                        if exp.experimento_completo():
                            conclusion = exp.generar_conclusion()
                            if conclusion and conclusion.get("concluyente"):
                                exp.guardar_en_obsidian(conclusion)
                                logger.info(
                                    "Experimento completo. Mejor nivel: %d pts — %s",
                                    conclusion["ganador"],
                                    conclusion["justificacion"],
                                )
                            elif conclusion:
                                logger.info(
                                    "Experimento trailing NO concluyente: %s",
                                    conclusion["justificacion"],
                                )
                    except Exception as exc_exp:
                        logger.debug("TrailingExperimentador al cerrar: %s", exc_exp)

                    # Nota Obsidian: ya no se genera aquí — el barrido
                    # ATLASProfesor.registrar_pendientes() (job de 10 min)
                    # la genera cuando el post-mortem está etiquetado, para
                    # que la lección incluya el veredicto y cubra también
                    # los cierres del Guardia.

        except Exception as exc:
            logger.error(f"check_open_trades error: {exc}", exc_info=True)

    # ── Actualización incremental de modelos ──────────────────────────────────

    def update_models_incrementally(self, resultado: str, pnl: float, direccion: str = ""):
        try:
            ts = _ahora()
            mejoro = 1 if pnl > 0 else 0
            with connect() as conn:
                # Win rate antes/después: últimas 20 ops cerradas (el trade actual ya está en DB)
                filas_raw = conn.execute(
                    "SELECT pnl FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
                    "ORDER BY fecha_cierre DESC LIMIT 21"
                ).fetchall()
                filas_antes = filas_raw[1:] if len(filas_raw) > 1 else []
                filas_despues = filas_raw[:20]
                acc_antes = (
                    sum(1 for r in filas_antes if r[0] > 0) / len(filas_antes)
                    if filas_antes
                    else 0.0
                )
                acc_despues = (
                    sum(1 for r in filas_despues if r[0] > 0) / len(filas_despues)
                    if filas_despues
                    else 0.0
                )
                conn.execute(
                    "INSERT INTO model_performance "
                    "(timestamp, agent_name, accuracy_antes, accuracy_despues, "
                    " ops_usadas, mejoro) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        ts,
                        "BackgroundEngine",
                        round(acc_antes, 4),
                        round(acc_despues, 4),
                        len(filas_despues),
                        mejoro,
                    ),
                )
                n_cerrados = conn.execute(
                    "SELECT COUNT(*) FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
                ).fetchone()[0]
            log_actividad(
                "MODEL",
                "ATLAS",
                f"Resultado registrado: {resultado} | PnL: {pnl:+.2f}",
                {"resultado": resultado, "pnl": pnl},
            )

            # Disparar reentrenamiento cada MIN_TRADES operaciones cerradas.
            # El reset va ANTES del trigger para que el ciclo n=20 dispare y
            # luego quede bloqueado; el siguiente reset ocurre en n=40.
            from training.retrain_scheduler import MIN_TRADES

            if n_cerrados % MIN_TRADES == 0 and n_cerrados > 0:
                self._reentrenamiento_ejecutado = False
            if n_cerrados >= MIN_TRADES and not self._reentrenamiento_ejecutado:
                self._reentrenamiento_ejecutado = True
                logger.info(
                    f"[APRENDIZAJE] {n_cerrados} operaciones cerradas — "
                    f"iniciando reentrenamiento en background..."
                )
                t = threading.Thread(target=self._reentrenar_en_hilo, daemon=True)
                t.start()

            # Refuerzo del LSTM por resultado de trade desactivado (2026-06-11):
            # mismo motivo que el aprendizaje online horario — 3 pasos de
            # gradiente sobre una sola muestra empeoraban la calibracion del
            # modelo (loss>0.69) sin señal real que aprender.
        except Exception as exc:
            logger.error(f"update_models_incrementally error: {exc}")

    def _reentrenar_en_hilo(self):
        """Reentrena el LSTM en un hilo separado y recarga el modelo en caliente."""
        try:
            from training.retrain_scheduler import reentrenar_modelos

            resumen = reentrenar_modelos()
            logger.info(
                f"[APRENDIZAJE] Reentrenamiento completado: "
                f"{resumen.get('resultado', '?')} | "
                f"acc {resumen.get('acc_anterior', 0):.4f} → "
                f"{resumen.get('acc_nueva', 0):.4f}"
            )
            # Hot-reload del modelo en PredictionAgent
            self._agentes["pred"].recargar_modelo()
            logger.info("[APRENDIZAJE] PredictionAgent recargó el modelo actualizado.")
        except Exception as exc:
            logger.error(f"_reentrenar_en_hilo error: {exc}", exc_info=True)

    # ── Aprendizaje continuo ─────────────────────────────────────────────────

    def _aprender_de_vela(
        self, ts: str, precio: float, senal: str, confianza: float, sig_out: dict
    ):
        """Registra el estado del mercado en Obsidian en cada vela 1m nueva."""
        try:
            from core.atlas_profesor import ATLASProfesor

            prof = ATLASProfesor()
            if not prof.activo:
                return
            contexto = {
                "regimen": sig_out.get("regimen_actual", "?"),
                "sesion": sig_out.get("momento_sesion", "?"),
                "volumen_relativo": float(sig_out.get("volumen_relativo", 1.0)),
                "tendencia_consenso": sig_out.get("tendencia_consenso", "?"),
                "tendencia_1h": sig_out.get("tendencia_1h", "?"),
            }
            prof.registrar_observacion_vela(ts, precio, senal, confianza, contexto)
        except Exception as exc:
            logger.debug("_aprender_de_vela: %s", exc)

    def _generar_resumen_diario(self):
        """Dispara el resumen diario de Obsidian al cierre del mercado."""
        try:
            from core.atlas_profesor import ATLASProfesor

            prof = ATLASProfesor()
            if prof.activo:
                prof.generar_resumen_diario()
                logger.info("[ATLAS] Resumen diario generado en Obsidian")
        except Exception as exc:
            logger.error("_generar_resumen_diario: %s", exc)

        try:
            from core.telegram_notifier import resumen_diario

            hoy = datetime.now(UTC).strftime("%Y-%m-%d")
            with connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*), "
                    "SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END), "
                    "SUM(pnl) "
                    "FROM trades WHERE fecha_cierre LIKE ?",
                    (hoy + "%",),
                ).fetchone()
            ops, wins, pnl = row[0] or 0, row[1] or 0, row[2] or 0.0
            if ops:
                resumen_diario(ops, wins, pnl, wins / ops * 100)
        except Exception as exc:
            logger.error("_generar_resumen_diario (telegram): %s", exc)

    # ── Arranque del scheduler ────────────────────────────────────────────────

    def start(self):
        # Banner de fuente de precio
        if self._ib and self._ib.conectado:
            logger.info("Broker conectado — precio via broker")
        elif self._broker_tipo == "simulado":
            logger.info("Modo simulado — precio via yfinance, fills simulados")
        else:
            # Un broker estaba configurado pero no conectó: aviso real (el launcher
            # lo pinta como "offline" y la fuente cae a yfinance).
            logger.warning("IB Gateway no disponible — usando yfinance")

        # Descarga inicial de velas 1h antes de arrancar el scheduler
        logger.info("Descargando velas 1h iniciales (7 días)...")
        self.actualizar_velas_1h()

        # Reconcilia posiciones cuyo take/stop se cruzó mientras el motor
        # estuvo caído — cierra al nivel teórico, no al precio fugado (evita
        # repetir el windfall del trade #76). Debe correr ANTES del scheduler
        # para que el Guardia no vea primero el precio actual fugado.
        logger.info("Reconciliando posiciones abiertas contra histórico...")
        self._reconciliar_trades_al_arranque()

        self._scheduler.add_job(
            self.run_cycle,
            trigger="interval",
            seconds=60,
            id="run_cycle",
            next_run_time=datetime.now(UTC),
            coalesce=True,
            misfire_grace_time=30,
            max_instances=2,
        )
        self._scheduler.add_job(
            self.check_open_trades,
            trigger="interval",
            seconds=60,
            id="check_trades",
            coalesce=True,
            misfire_grace_time=30,
        )
        self._scheduler.add_job(
            self.check_stops_basico,
            trigger="interval",
            seconds=20,
            id="check_stops_basico",
            coalesce=True,
            misfire_grace_time=15,
            max_instances=2,
        )
        self._scheduler.add_job(
            self.actualizar_velas_1h,
            trigger="interval",
            hours=1,
            id="actualizar_1h",
            coalesce=True,
            misfire_grace_time=120,
        )
        self._scheduler.add_job(
            self._ejecutar_etiquetado_contrafactuales,
            trigger="interval",
            minutes=10,
            id="etiquetar_contrafactuales",
            coalesce=True,
            misfire_grace_time=300,
        )
        self._scheduler.add_job(
            self._ejecutar_profesor_atlas,
            trigger="interval",
            minutes=15,
            id="profesor_atlas",
            coalesce=True,
            misfire_grace_time=600,
        )
        self._scheduler.add_job(
            self._generar_resumen_diario,
            trigger="cron",
            hour=20,
            minute=10,  # 16:10 ET (EDT=UTC-4) — 5 min después del cierre
            timezone="UTC",
            id="resumen_diario",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=1800,
        )
        self._scheduler.add_job(
            self._ejecutar_backup,
            trigger="cron",
            hour=8,
            minute=0,  # 04:00 ET — fuera de horario de mercado
            timezone="UTC",
            id="backup_diario",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_evaluar_modo,
            trigger="cron",
            hour=8,
            minute=15,  # justo después del backup
            timezone="UTC",
            id="evaluar_modo_diario",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_validar_obsidian,
            trigger="cron",
            hour=8,
            minute=30,  # después de evaluar_modo, fuera de horario de mercado
            timezone="UTC",
            id="validar_obsidian_diario",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # Catch-up: estos dos jobs producen una serie diaria en la DB. Si el
        # motor no estaba vivo a su hora, el cron pierde el día entero; aquí
        # se recupera al arranque comprobando si ya existe la fila del día.
        hoy_utc = datetime.now(UTC).strftime("%Y-%m-%d")
        ayer_utc = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        self._scheduler.add_job(
            self._ejecutar_lesson_diaria,
            trigger="cron",
            hour=8,
            minute=45,  # después de validar_obsidian, fuera de horario de mercado
            timezone="UTC",
            id="lesson_diaria",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
            # la lección de las 08:45 es la del día ANTERIOR (fecha=_ayer_utc())
            **_catch_up_diario(8, 45, _hay_registro_dia("daily_lessons", "fecha", ayer_utc)),
        )
        self._scheduler.add_job(
            self._ejecutar_sentiment_diario,
            trigger="cron",
            hour=8,
            minute=50,  # después de lesson_diaria
            timezone="UTC",
            id="sentiment_diario",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
            **_catch_up_diario(8, 50, _hay_registro_dia("market_sentiment", "timestamp", hoy_utc)),
        )
        self._scheduler.add_job(
            self._ejecutar_descubridor_patrones,
            trigger="cron",
            hour=9,
            minute=0,  # después de sentiment, fuera de mercado
            timezone="UTC",
            id="descubridor_patrones",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_nudge_practica,
            trigger="cron",
            day_of_week="mon-fri",
            hour=13,
            minute=25,  # 09:25 ET — 5 min antes de la apertura RTH
            timezone="UTC",
            id="nudge_practica",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=1800,
        )
        self._scheduler.add_job(
            self._ejecutar_estudio_mercado,
            trigger="cron",
            hour=9,
            minute=5,  # después del descubridor
            timezone="UTC",
            id="estudio_mercado",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_registro_cambios,
            trigger="cron",
            hour=9,
            minute=15,  # después del estudio de mercado
            timezone="UTC",
            id="registro_cambios",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        next_sun = _next_sunday_13utc()
        self._scheduler.add_job(
            self._generar_reporte_semanal,
            trigger="cron",
            day_of_week="sun",
            hour=13,
            minute=0,
            id="reporte_semanal",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
            next_run_time=next_sun,
        )
        self._scheduler.add_job(
            self._ejecutar_evaluar_filtros,
            trigger="cron",
            day_of_week="sun",
            hour=13,
            minute=30,  # después del reporte semanal
            id="evaluar_filtros_semanal",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_meta_auc_tracker,
            trigger="cron",
            day_of_week="sun",
            hour=14,
            minute=0,  # después de evaluar_filtros (Etapa 3 sombra)
            id="meta_auc_tracker_semanal",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._ejecutar_minar_ideas,
            trigger="cron",
            day_of_week="sun",
            hour=14,
            minute=30,  # después del meta tracker — carril máquina del rumbo fusionado
            id="minar_ideas_semanal",
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=3600,
        )
        logger.info("Scheduler iniciado. Ciclo cada 60s | Velas 1h cada hora.")
        logger.info(
            "Job reporte semanal: domingos 13:00 UTC | proximo: %s",
            next_sun.strftime("%Y-%m-%d %H:%M UTC"),
        )
        self._scheduler.start()

    def _ejecutar_meta_auc_tracker(self):
        """Etapa 3 (sombra): mide la evolución del AUC del meta-modelo apex_safe
        a medida que crecen los trades en vivo. Registra historia + nota Obsidian."""
        try:
            from training.meta_auc_tracker import evaluar_y_registrar

            s = evaluar_y_registrar()
            auc = s.get("auc_apex_safe")
            logger.info(
                "Meta-AUC tracker: n=%d, AUC apex_safe=%s, gate(0.55)=%s",
                s.get("n_trades", 0),
                f"{auc:.3f}" if isinstance(auc, (int, float)) else "n/a",
                "SÍ" if s.get("supera_gate") else "no",
            )
        except Exception as exc:
            logger.warning("meta_auc_tracker: %s", exc)

    def _generar_reporte_semanal(self):
        try:
            from core.report_generator import ReportGenerator

            gen = ReportGenerator()
            ruta = gen.generate_weekly_report()
            logger.info("Reporte semanal generado: %s", ruta)
            try:
                from plyer import notification

                notification.notify(
                    title="ATLAS — Reporte semanal",
                    message=f"Reporte guardado en {ruta}",
                    timeout=10,
                )
            except Exception:
                pass
            try:
                from core.telegram_notifier import resumen_semanal

                resumen_semanal(gen.resumen_telegram())
            except Exception as exc:
                logger.error("Reporte semanal (telegram): %s", exc)
        except Exception as exc:
            logger.error("Error generando reporte semanal: %s", exc)
        try:
            from core.atlas_profesor import ATLASProfesor

            ATLASProfesor().generar_resumen_semanal()
        except Exception as exc:
            logger.error("ATLASProfesor resumen semanal error: %s", exc)

    def _ejecutar_backup(self):
        try:
            from tools.backup_atlas import ejecutar_backup

            ejecutar_backup()
        except Exception as exc:
            logger.error("Error ejecutando backup diario: %s", exc)

    def _ejecutar_evaluar_modo(self):
        try:
            from tools.evaluar_modo import evaluar

            evaluar()
        except Exception as exc:
            logger.error("Error ejecutando evaluar_modo: %s", exc)

    def _ejecutar_descubridor_patrones(self):
        """Extrae reglas candidatas de las señales contrafactuales etiquetadas
        y las escribe al vault (Patrones/patrones-descubiertos.md). Sale en
        silencio mientras no haya >=500 muestras etiquetadas."""
        try:
            from tools.descubridor_patrones import descubrir

            descubrir()
        except Exception as exc:
            logger.warning("descubridor_patrones: %s", exc)

    def _ejecutar_minar_ideas(self):
        """Carril máquina del rumbo fusionado: pasa las reglas del descubridor
        por las 3 compuertas del harness sobre el 20% fuera-de-muestra (con
        Bonferroni) y espeja el examen en Patrones/patrones-harness.md."""
        try:
            from training.minar_ideas import guardar, validar_reglas

            res = validar_reglas()
            guardar(res)
            aprobadas = sum(1 for r in res.reglas if r.votos == 3)
            logger.info(
                "minar_ideas: %d reglas examinadas, %d pasan el harness (3/3)",
                res.k_reglas,
                aprobadas,
            )
        except Exception as exc:
            logger.warning("minar_ideas: %s", exc)

    def _ejecutar_registro_cambios(self):
        """Registra los commits nuevos del repo en Wiki/cambios-del-sistema.md
        con snapshot de rendimiento — permite correlacionar cambios del código
        con cambios en los resultados."""
        try:
            from tools.registrar_cambios import registrar

            registrar()
        except Exception as exc:
            logger.warning("registrar_cambios: %s", exc)

    def _ejecutar_evaluar_filtros(self):
        """Mide cada filtro de entrada contra las señales contrafactuales
        etiquetadas: ¿las señales que bloqueó habrían ganado o perdido?
        Escribe Wiki/filtros-vs-contrafactuales.md + storage/evaluacion_filtros.json."""
        try:
            from tools.evaluar_filtros import evaluar

            evaluar()
        except Exception as exc:
            logger.warning("evaluar_filtros: %s", exc)

    def _ejecutar_estudio_mercado(self):
        """Actualiza el estudio diario de comportamiento del mercado
        (Wiki/comportamiento-mercado.md + storage/comportamiento_mercado.json)."""
        try:
            from tools.estudio_mercado import estudiar

            estudiar()
        except Exception as exc:
            logger.warning("estudio_mercado: %s", exc)

    def _ejecutar_etiquetado_contrafactuales(self):
        """Rellena el precio a 15/30/60 min de las señales contrafactuales
        pendientes y el post-mortem de trades cerrados (cierre correcto
        vs prematuro)."""
        try:
            n = etiquetar_contrafactuales()
            if n:
                logger.info("Contrafactuales: %d señales etiquetadas", n)
        except Exception as exc:
            logger.warning("etiquetar_contrafactuales: %s", exc)
        try:
            n = etiquetar_postmortem()
            if n:
                logger.info("Post-mortem: %d trades etiquetados", n)
        except Exception as exc:
            logger.warning("etiquetar_postmortem: %s", exc)
        # ETAPA 2 (modo sombra): recalcula el riesgo estilo-Apex y lo registra
        # por operación. No impone nada — solo apunta para que el cerebro aprenda.
        try:
            sh = _leer_apex_shadow()
            if sh.get("activo"):
                snap = apex_shadow_recalcular(
                    cuenta=sh["cuenta"],
                    trailing=sh["trailing"],
                    dll=sh["dll"],
                    lock_buffer=sh["lock_buffer"],
                    consistencia_pct=sh["consistencia_pct"],
                )
                cons = (
                    f"{snap['mejor_dia_pct']:.0%}" if snap["mejor_dia_pct"] is not None else "n/a"
                )
                logger.info(
                    "Apex-sombra: equity $%.0f (objetivo +$3000, progreso $%+.0f) | "
                    "margen al trailing $%.0f (mín histórico $%.0f) | "
                    "breaches trailing=%d, DLL=%d | consistencia mejor día=%s "
                    "(límite %.0f%%) %s",
                    snap["equity"],
                    snap["progreso_objetivo"],
                    snap["margen_trailing"],
                    snap["min_margen_historico"] or 0,
                    snap["breaches_trailing"],
                    snap["breaches_dll"],
                    cons,
                    snap["consistencia_pct_limite"] * 100,
                    "OK" if snap["consistencia_ok"] else "⚠ VIOLA",
                )
                self._alertar_apex_shadow_breach(snap)
        except Exception as exc:
            logger.warning("apex_shadow_recalcular: %s", exc)
        try:
            from core.atlas_profesor import ATLASProfesor

            n = ATLASProfesor().registrar_pendientes()
            if n:
                logger.info("ATLASProfesor: %d notas de operación generadas", n)
        except Exception as exc:
            logger.warning("ATLASProfesor.registrar_pendientes: %s", exc)

    def _alertar_apex_shadow_breach(self, snap: dict):
        """Avisa (log + activity_log) cuando la sombra detecta un NUEVO breach
        de trailing/DLL que tendría una cuenta Apex. Deduplicado por DB para no
        repetir en cada barrido ni tras reinicios. No impone nada."""
        try:
            viola_cons = 0 if snap.get("consistencia_ok", True) else 1
            total = int(snap["breaches_trailing"]) + int(snap["breaches_dll"]) + viola_cons
            if total <= 0:
                return
            firma = f"tr={snap['breaches_trailing']},dll={snap['breaches_dll']},cons={viola_cons}"
            with connect() as conn:
                ya = conn.execute(
                    "SELECT 1 FROM activity_log WHERE tipo='APEX_SHADOW' "
                    "AND datos_json LIKE ? LIMIT 1",
                    (f"%{firma}%",),
                ).fetchone()
            if ya:
                return
            cons_txt = (
                ""
                if not viola_cons
                else f" | consistencia VIOLADA (mejor día "
                f"{snap['mejor_dia_pct']:.0%} > {snap['consistencia_pct_limite']:.0%})"
            )
            logger.warning(
                "[Apex-sombra] Con reglas Apex, ATLAS habría tenido %d señal(es) de "
                "riesgo (trailing=%d, DLL=%d, consistencia=%d). NO se impone nada "
                "(modo sombra) — registrado para aprendizaje%s. Ver "
                "Wiki/plan-transicion-apex.",
                total,
                snap["breaches_trailing"],
                snap["breaches_dll"],
                viola_cons,
                cons_txt,
            )
            log_actividad(
                "APEX_SHADOW",
                "ATLAS",
                f"Riesgo sombra Apex: trailing={snap['breaches_trailing']}, "
                f"DLL={snap['breaches_dll']}, consistencia={viola_cons} | "
                f"equity ${snap['equity']:.0f}",
                {"firma": firma, "snap": snap},
            )
        except Exception as exc:
            logger.debug("_alertar_apex_shadow_breach: %s", exc)

    def _ejecutar_validar_obsidian(self):
        """Valida que Auto-ObsidianContexto siga citando razones que el vault
        realmente respalda, y que el contenido curado siga representando la
        evidencia real — avisa por Telegram solo si encuentra algo nuevo.
        Solo lectura: no modifica el vault ni config.yaml (ver tools/validar_obsidian.py)."""
        try:
            from tools.validar_obsidian import validar

            validar()
        except Exception as exc:
            logger.error("Error ejecutando validar_obsidian: %s", exc)

    def _ejecutar_lesson_diaria(self):
        """Genera la lección del día anterior y actualiza el perfil de trader
        con TODAS las operaciones cerradas (incluye autonomas/simuladas), para
        que ATLAS aprenda dia a dia de sus propios trades."""
        try:
            from core.lesson_generator import _ayer_utc, generate_daily_lesson

            generate_daily_lesson(fecha=_ayer_utc())
        except Exception as exc:
            logger.error("Error generando lección diaria: %s", exc)
        try:
            from core.lesson_generator import analyze_trader_profile

            analyze_trader_profile()
        except Exception as exc:
            logger.error("Error analizando perfil de trader: %s", exc)

    def _ejecutar_profesor_atlas(self):
        """El motor decide, el profesor evalúa: registra los trades autónomos
        recientes como decisiones del 'alumno ATLAS' (autor='atlas', mismas
        fricciones que a un humano) y cierra el learning loop. Las revisiones
        del alumno humano solo se consumen aquí si Telegram está configurado
        (la lección le llega al móvil); si no, se dejan para la app/loop."""
        try:
            from core.profesor_tiempo_real import ProfesorTiempoReal
            from core.telegram_notifier import _credenciales, send_telegram

            prof = ProfesorTiempoReal()
            nuevos = prof.registrar_decisiones_atlas()
            if nuevos:
                logger.info(
                    "Profesor: %d trades del motor registrados como alumno ATLAS", len(nuevos)
                )
            for txt in prof.revisar_decisiones(autor="atlas"):
                logger.info("Profesor revisó decisión de ATLAS:\n%s", txt)
            if _credenciales():
                for txt in prof.revisar_decisiones(autor="humano"):
                    send_telegram(txt)
                    logger.info("Profesor revisó decisión humana (lección → Telegram)")
        except Exception as exc:
            logger.warning("profesor_atlas: %s", exc)

    def _ejecutar_nudge_practica(self):
        """Recordatorio de práctica deliberada antes de la apertura ET: si el
        usuario no ha registrado decisiones con el Profesor, Telegram se lo
        recuerda con su racha real (las compuertas A-C de rumbo.md son de USO)."""
        try:
            from core.nudge_practica import enviar_nudge

            enviar_nudge()
        except Exception as exc:
            logger.warning("nudge_practica: %s", exc)

    def _ejecutar_sentiment_diario(self):
        """Recolecta sentiment de mercado (titulares yfinance, gratis) y lo
        guarda en market_sentiment para análisis futuro. Solo recopilación
        de datos: todavía no influye en las decisiones de SignalAgent."""
        try:
            from tools.sentiment_collector import recolectar

            recolectar()
        except Exception as exc:
            logger.error("Error recolectando sentiment de mercado: %s", exc)

    def stop(self):
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        logger.info("BackgroundEngine detenido.")
