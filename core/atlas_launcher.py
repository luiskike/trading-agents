"""Interfaz de terminal amigable para ATLAS con auto-restart y filtrado de ruido."""

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).parent.parent

# ── Colores ANSI ───────────────────────────────────────────────────────────────
G = "\033[92m"
Y = "\033[93m"
R = "\033[91m"
C = "\033[96m"
W = "\033[97m"
DM = "\033[2m"
B = "\033[1m"
Z = "\033[0m"
BG_WIN = "\033[42m\033[30m"
BG_LOSS = "\033[41m\033[97m"
BG_INFO = "\033[44m\033[97m"

# ── Estado global del sistema ──────────────────────────────────────────────────
_state: dict = {
    "op": None,
    "ib_estado": "DESCONOCIDO",  # CONECTADO | YFINANCE | REINTENTANDO
    "ib_intento": 0,
    "ultimo_precio": None,
    "ultimo_ciclo": None,
    "watchdog_ok": True,
    "reinicios_watchdog": 0,
    "fin_semana_banner": False,  # True tras mostrar el banner de mercado cerrado
}


# ── SQLite helpers ─────────────────────────────────────────────────────────────
def _check_open_trades() -> list:
    db = ROOT / "storage" / "trading.db"
    if not db.exists():
        return []
    try:
        conn = sqlite3.connect(str(db), timeout=5)
        rows = conn.execute(
            "SELECT id, direccion, precio_entrada, stop, take, fecha_apertura "
            "FROM trades WHERE fecha_cierre IS NULL ORDER BY id"
        ).fetchall()
        conn.close()
        return [
            {"id": r[0], "dir": r[1], "entrada": r[2], "stop": r[3], "take": r[4], "apertura": r[5]}
            for r in rows
        ]
    except Exception:
        return []


def _elapsed(apertura: str) -> str:
    try:
        fecha = datetime.fromisoformat(apertura)
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=UTC)
        delta = datetime.now(UTC) - fecha
        h = int(delta.total_seconds() // 3600)
        m = int((delta.total_seconds() % 3600) // 60)
        return f"{h}h {m:02d}min" if h else f"{m}min"
    except Exception:
        return "?"


# ── Watchdog status ────────────────────────────────────────────────────────────
def _leer_watchdog_status() -> str:
    try:
        txt = (ROOT / "storage" / "watchdog_status.txt").read_text(encoding="utf-8").strip()
        if txt:
            # Extraer solo la parte relevante: "OK | HB hace 45s | reinicios_hora=0"
            # o "REINICIANDO — ..." o "ALERTA: ..."
            partes = re.sub(r"^\[.*?\]\s*", "", txt)
            return partes
    except Exception:
        pass
    return "no iniciado"


def _leer_watchdog_reinicios() -> int:
    try:
        data = json.loads((ROOT / "storage" / "watchdog_state.json").read_text())
        reinicios = data.get("reinicios", [])
        ahora = datetime.now(UTC)
        from datetime import timedelta

        hace_1h = ahora - timedelta(hours=1)
        return sum(1 for r in reinicios if datetime.fromisoformat(r) > hace_1h)
    except Exception:
        return 0


# ── Panel de estado IB + Watchdog ──────────────────────────────────────────────
def _imprimir_panel_ib(motivo: str = ""):
    """Imprime una línea de estado actualizada de IB y watchdog."""
    t = _t()
    estado = _state["ib_estado"]

    if estado == "CONECTADO":
        ib_s = f"{G}{B}● IB Gateway{Z}{G} conectado — precio tiempo real{Z}"
    elif estado == "REINTENTANDO":
        n = _state["ib_intento"]
        ib_s = f"{Y}{B}↻ IB Gateway{Z}{Y} reconectando (intento {n}/2) — usando yfinance mientras...{Z}"
    else:
        ib_s = f"{Y}◌ IB Gateway offline — usando yfinance (datos 15min delay){Z}"

    wd_reinicios = _leer_watchdog_reinicios()
    if wd_reinicios == 0:
        wd_s = f"{G}Watchdog ✓{Z}"
    elif wd_reinicios < 3:
        wd_s = f"{Y}Watchdog ⚠ {wd_reinicios} reinicio(s)/hora{Z}"
    else:
        wd_s = f"{R}Watchdog ✗ {wd_reinicios} reinicios/hora — revisar watchdog.log{Z}"

    sep = f"{DM}{'─' * 45}{Z}"
    print(f"\n{sep}")
    print(f"  [{t}] {ib_s}")
    if motivo:
        print(f"  {DM}→ {motivo}{Z}")
    print(f"  [{t}] {wd_s}")
    print(f"{sep}", flush=True)


# ── Operaciones abiertas ───────────────────────────────────────────────────────
def _show_open_trades(trades: list):
    for t in trades:
        entrada = f"{t['entrada']:,.2f}" if t["entrada"] else "?"
        stop_s = f"{int(t['stop']):,}" if t["stop"] else "N/A"
        take_s = f"{int(t['take']):,}" if t["take"] else "N/A"
        elapsed = _elapsed(t["apertura"]) if t["apertura"] else "?"
        dir_s = t["dir"] or "?"
        print(f"{Y}{B}╔══════════════════════════════════════╗")
        print("║  ⚠ OPERACION ABIERTA DETECTADA      ║")
        print(f"║  #{t['id']} | {dir_s} | Entrada: {entrada:<24}║")
        print(f"║  Stop: {stop_s:<12} Take: {take_s:<17}║")
        print(f"║  Abierta hace: {elapsed:<23}║")
        print(f"╚══════════════════════════════════════╝{Z}", flush=True)


# ── Patrones de ruido ──────────────────────────────────────────────────────────
_NOISE = re.compile(
    r"All log messages before absl|"
    r"I\d{4} \d{2}:\d{2}:\d{2}\.\d+|"
    r"oneDNN custom operations|"
    r"TensorFlow GPU support|"
    r"Compiled the loaded model|"
    r"compile_metrics|"
    r"cpu_feature_guard|"
    r"TF_ENABLE_ONEDNN|"
    r"rebuild TensorFlow|"
    r"InitializeLog|"
    r"TensorFlow binary is optimized|"
    r"SSE3|SSE4|AVX|FMA|"
    r"Tablas OK en:|"
    r"PredictionAgent.*Modelo cargado|"
    r"HEARTBEAT|"
    r"fetch_calendar|"
    r"Job reporte semanal|"
    r"BackgroundEngine iniciado|"
    r"Agentes cargados correctamente|"
    r"Motor iniciado.*Ctrl|"
    r"Presiona Ctrl|"
    r"auto_trade: ya hay|"
    r"auto_trade: l.mite|"
    r"auto_trade: drawdown|"
    r"Synchronization complete|"
    r"Warning 2104|Warning 2107|Warning 2158|"
    r"Connecting to 127|"
    r"Logged on to server|"
    r"API connection ready|"
    r"Disconnecting"
)

# Mensajes IB redundantes cuando ya se mostró el retry
_IB_REDUNDANTE = re.compile(
    r"Peer closed connection|"
    r"clientId \d+ already in use"
)


def _t() -> str:
    return datetime.now().strftime("%H:%M")


def _enable_ansi():
    if sys.platform == "win32":
        try:
            import ctypes

            k = ctypes.windll.kernel32
            k.SetConsoleMode(k.GetStdHandle(-11), 7)
        except Exception:
            pass


def _pnl_flotante(precio: float, op: dict) -> str:
    entrada = op.get("entrada")
    if not entrada:
        return ""
    direccion = op["dir"]
    stop_val = op.get("stop")
    take_val = op.get("take")

    # Precio efectivo de salida: si el precio ya cruzó el stop o el take, la
    # posición está a punto de cerrarse EN ESE NIVEL (la guardia/reconciliación
    # la cierra ahí). El mark-to-market crudo engaña en ese caso: un trailing
    # que bloqueó ganancia por encima de la entrada se mostraba como pérdida
    # profunda (caso OP#77: -$708 en pantalla cuando cerró +$106).
    precio_efectivo = precio
    nivel_tocado = None
    if direccion == "BUY":
        if stop_val is not None and precio <= stop_val:
            precio_efectivo, nivel_tocado = stop_val, "stop"
        elif take_val is not None and precio >= take_val:
            precio_efectivo, nivel_tocado = take_val, "take"
    else:  # SELL
        if stop_val is not None and precio >= stop_val:
            precio_efectivo, nivel_tocado = stop_val, "stop"
        elif take_val is not None and precio <= take_val:
            precio_efectivo, nivel_tocado = take_val, "take"

    pnl = ((entrada - precio_efectivo) if direccion == "SELL" else (precio_efectivo - entrada)) * 2
    sign = "+" if pnl >= 0 else ""
    stop_dist = f"{abs(precio - stop_val):.0f}pts" if stop_val else "N/A"
    take_dist = f"{abs(precio - take_val):.0f}pts" if take_val else "N/A"
    ganancia_pts = (precio - entrada) if direccion == "BUY" else (entrada - precio)
    trailing_movido = stop_val is not None and (
        (direccion == "BUY" and stop_val > entrada) or (direccion == "SELL" and stop_val < entrada)
    )
    if nivel_tocado:
        trailing_s = f"{nivel_tocado.upper()} cruzado → cierre pendiente"
    elif trailing_movido:
        trailing_s = f"Trailing: {stop_val:,.0f}"
    elif ganancia_pts >= 100:
        trailing_s = "Trailing ACTIVO"
    else:
        faltan = max(0.0, 100.0 - ganancia_pts)
        trailing_s = f"Trailing en: {faltan:.0f}pts"
    return (
        f"📊 OP#{op['id']} {direccion} | PnL: {sign}${pnl:.2f} | "
        f"Stop: {stop_dist} | Take: {take_dist} | {trailing_s}"
    )


def _leer_razon_hold(conf_str: str, umbral_str: str) -> str:
    conf = int(conf_str.rstrip("%"))
    umbral = int(umbral_str.rstrip("%"))
    if conf < umbral:
        return f"Confianza bajo umbral ({conf_str} < {umbral_str})"
    try:
        db = ROOT / "storage" / "trading.db"
        con = sqlite3.connect(str(db), timeout=3)
        row = con.execute(
            "SELECT output_json FROM agent_outputs "
            "WHERE agent_name='SignalAgent' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        con.close()
        if not row:
            return f"Confianza {conf_str} (sin detalle)"
        d = json.loads(row[0])
    except Exception:
        return f"Confianza {conf_str}"

    score = float(d.get("razon_tecnica", 0.0))
    prob = float(d.get("razon_predictiva", 0.5))
    votos = d.get("votos", {})
    tend_1h = d.get("tendencia_1h", "")
    tend_cons = d.get("tendencia_consenso", "")
    tend_fuerza = float(d.get("tendencia_fuerza", 0.0))
    conf_vol = d.get("confirmacion_volumen", "")
    vol_rel = float(d.get("volumen_relativo", 1.0))
    day_type = d.get("day_type", "")

    if score > 0 and prob >= 0.5:
        candidato = "BUY"
    elif score < 0 and prob <= 0.5:
        candidato = "SELL"
    else:
        candidato = None

    if conf_vol == "BAJISTA_FUERTE" and candidato == "BUY":
        return f"Volumen bajista confirmado (x{vol_rel:.1f} promedio)"
    if tend_fuerza > 0.5 and tend_cons in ("BAJISTA", "ALCISTA"):
        if (candidato == "BUY" and tend_cons == "BAJISTA") or (
            candidato == "SELL" and tend_cons == "ALCISTA"
        ):
            detalle = "bloqueó" if tend_fuerza > 0.7 else "umbral +30%"
            return f"Tendencia {tend_1h} {tend_cons} (fuerza {tend_fuerza:.1f}) — {detalle}"
    if day_type == "BAJISTA" and candidato == "BUY":
        return "DayType BAJISTA — BUY bloqueado para hoy"
    if candidato and votos:
        a_favor = sum(1 for v in votos.values() if v.get("signal") == candidato)
        if a_favor == 0:
            return f"Consenso 0/{len(votos)} votos {candidato}"
    if score > 0.3 and candidato == "SELL":
        return f"Score técnico alcista ({score:+.2f}) contradice SELL"
    if score < -0.3 and candidato == "BUY":
        return f"Score técnico bajista ({score:+.2f}) contradice BUY"
    if candidato is None:
        if score < -0.3 and prob > 0.5:
            return f"Score técnico bajista ({score:+.2f}) vs LSTM alcista ({prob:.0%}) — señales opuestas"
        if score > 0.3 and prob < 0.5:
            return f"Score técnico alcista ({score:+.2f}) vs LSTM bajista ({prob:.0%}) — señales opuestas"
        return "Score y LSTM neutros — sin dirección candidata"
    return f"Confianza {conf_str} (sin señal direccional)"


# ── Procesador de líneas de log ────────────────────────────────────────────────
def format_line(raw: str) -> str | None:
    line = raw.rstrip()
    if not line:
        return None
    if _NOISE.search(line):
        return None

    t = _t()

    m_info = re.match(r"^\d{2}:\d{2}:\d{2} \[INFO\] (.+)$", line)
    m_warn = re.match(r"^\d{2}:\d{2}:\d{2} \[WARNING\] (.+)$", line)
    m_err = re.match(r"^\d{2}:\d{2}:\d{2} \[ERROR\] (.+)$", line)

    # ── WARNINGs ──────────────────────────────────────────────────────────────
    if m_warn:
        txt = m_warn.group(1)
        if _NOISE.search(txt):
            return None

        # IB Gateway cayó → yfinance
        if "IB Gateway no disponible" in txt:
            if _state["ib_estado"] != "YFINANCE":
                _state["ib_estado"] = "YFINANCE"
                return (
                    f"\n{Y}{'─' * 45}\n"
                    f"  [{t}] {B}⚠ IB Gateway offline{Z}{Y}\n"
                    f"  Fuente de precio: yfinance (datos 15min delay)\n"
                    f"  ATLAS sigue operando normalmente.\n"
                    f"{'─' * 45}{Z}"
                )
            return None  # ya se mostró

        # Scheduler bloqueado
        if "maximum number of running instances" in txt:
            return f"{Y}  [{t}] ⚠ Ciclo demorado — scheduler esperando instancia anterior{Z}"

        # Run time missed
        if "was missed" in txt:
            return f"{Y}  [{t}] ⚠ Ciclo saltado (motor ocupado){Z}"

        return f"{Y}  [{t}] ⚠ {txt[:90]}{Z}"

    # ── ERRORs ────────────────────────────────────────────────────────────────
    if m_err:
        txt = m_err.group(1)

        # Error 326 — clientId en uso (parte del retry, mostrar contexto claro)
        if "326" in txt or "clientId" in txt.lower():
            _state["ib_estado"] = "REINTENTANDO"
            return (
                f"\n{Y}{'─' * 45}\n"
                f"  [{t}] {B}↻ IB Gateway: clientId ocupado{Z}{Y}\n"
                f"  El proceso anterior no liberó la conexión aún.\n"
                f"  Reintentando automáticamente en 18s...\n"
                f"{'─' * 45}{Z}"
            )

        # Peer closed (consecuencia del 326, filtrar si ya se mostró el 326)
        if _IB_REDUNDANTE.search(txt):
            return None

        # TimeoutError de IB (parte de un retry o IB Gateway no disponible)
        if "TimeoutError" in txt and _state["ib_estado"] in ("REINTENTANDO", "YFINANCE"):
            return None  # ya se mostró el contexto

        # API connection failed
        if "API connection failed" in txt:
            if _state["ib_estado"] == "REINTENTANDO":
                _state["ib_estado"] = "YFINANCE"
                return f"  [{t}] {Y}↻ Todos los reintentos IB agotados — usando yfinance{Z}"
            return None

        return f"{R}  [{t}] ✗ ERROR: {txt[:90]}{Z}"

    # ── INFOs ─────────────────────────────────────────────────────────────────
    if m_info:
        msg = m_info.group(1)

        # ── IB conectado exitosamente ─────────────────────────────────────────
        if "IBConnector: conectado" in msg:
            prev = _state["ib_estado"]
            _state["ib_estado"] = "CONECTADO"
            _state["ib_intento"] = 0
            cuenta = re.search(r"cuenta=(\S+)", msg)
            cuenta_s = cuenta.group(1) if cuenta else "?"
            if prev in ("YFINANCE", "REINTENTANDO", "DESCONOCIDO"):
                return (
                    f"\n{G}{'─' * 45}\n"
                    f"  [{t}] {B}✅ IB Gateway reconectado{Z}{G}\n"
                    f"  Cuenta: {cuenta_s} — precio ahora en tiempo real\n"
                    f"{'─' * 45}{Z}"
                )
            return f"{G}  [{t}] ✅ IB Gateway conectado — cuenta {cuenta_s}{Z}"

        # ── IB precio inicial ─────────────────────────────────────────────────
        if "IB precio inicial" in msg:
            precio = re.search(r":\s*([\d,]+\.?\d*)", msg)
            precio_s = precio.group(1) if precio else "?"
            _state["ib_estado"] = "CONECTADO"
            return f"{G}  [{t}] ✅ IB precio inicial recibido: {precio_s}{Z}"

        # ── IB retry (nuevo mensaje del IBConnector) ──────────────────────────
        if "reintentando en" in msg and "clientId" in msg:
            m = re.search(r"intento (\d+)/(\d+)", msg)
            n = int(m.group(1)) if m else 1
            espera = re.search(r"en (\d+)s", msg)
            secs = espera.group(1) if espera else "18"
            _state["ib_estado"] = "REINTENTANDO"
            _state["ib_intento"] = n
            return f"  [{t}] {Y}↻ IB: reintentando conexión (intento {n}/2) en {secs}s...{Z}"

        # ── Hilo de precio IB terminó ─────────────────────────────────────────
        if "_hilo_precio_loop" in msg and "terminado" in msg:
            _state["ib_estado"] = "YFINANCE"
            return (
                f"\n{Y}{'─' * 45}\n"
                f"  [{t}] ⚠ IB precio: hilo de datos terminado\n"
                f"  Causa: {msg.split('—')[1].strip() if '—' in msg else 'desconexión IB'}\n"
                f"  Precio cambiará a yfinance en el próximo ciclo.\n"
                f"{'─' * 45}{Z}"
            )

        # ── Ciclo ─────────────────────────────────────────────────────────────
        c = re.match(r"Ciclo: NQ ([\d,]+\.?\d*) \| (\w+) (\d+%) / (\d+%) umbral(.*)", msg)
        if c:
            precio, senal, conf, umbral, sufijo_raw = (
                c.group(1),
                c.group(2),
                c.group(3),
                c.group(4),
                c.group(5) or "",
            )
            entrando = "ENTRANDO" in sufijo_raw
            _state["ultimo_precio"] = precio
            _state["ultimo_ciclo"] = _t()

            # ── Fin de semana: mercado cerrado ────────────────────────────────
            if senal == "HOLD" and conf == "0%" and datetime.now().weekday() >= 5:
                if not _state["fin_semana_banner"]:
                    _state["fin_semana_banner"] = True
                    from datetime import timedelta as _td

                    hoy = datetime.now()
                    dias_lunes = (7 - hoy.weekday()) % 7 or 7
                    lunes = (hoy + _td(days=dias_lunes)).strftime("%a %d %b")
                    return (
                        f"\n{DM}{'─' * 45}{Z}\n"
                        f"{R}{B}  [{t}] 🔴 MERCADO CERRADO — Fin de semana{Z}\n"
                        f"{DM}  NQ último precio: {precio} (viernes){Z}\n"
                        f"{DM}  Reabre: {lunes}, 9:30 AM ET  |  ATLAS en standby{Z}\n"
                        f"{DM}{'─' * 45}{Z}"
                    )
                return f"{DM}  [{t}] — standby (mercado cerrado){Z}"

            tend_part = ""
            m_tend = re.search(r"(Tend\w+: \w+)", sufijo_raw)
            if m_tend:
                es_alerta = "← alerta" in sufijo_raw or "<- alerta" in sufijo_raw
                tend_part = (
                    f"  {R if es_alerta else Y}{m_tend.group(1)}{'  ⚠' if es_alerta else ''}{Z}"
                )

            # Indicador IB/yfinance al lado del precio
            fuente = f"{G}[IB]{Z}" if _state["ib_estado"] == "CONECTADO" else f"{DM}[yf]{Z}"

            op_suffix = ""
            op = _state["op"]
            if op:
                try:
                    op_suffix = f"{Z}{C}  " + _pnl_flotante(float(precio.replace(",", "")), op)
                except Exception:
                    pass

            if senal in ("BUY", "SELL") and entrando:
                return (
                    f"{C}{B}  [{t}] ★ Analizando... NQ: {precio} {fuente} | "
                    f"Confianza: {conf} / {umbral} | {senal} → ENTRANDO"
                    f"{tend_part}{op_suffix}{Z}"
                )

            linea = (
                f"{G}  [{t}] ✓ Analizando... NQ: {precio} {fuente} | "
                f"Confianza: {conf} / {umbral} | {senal}{tend_part}{op_suffix}{Z}"
            )
            if senal == "HOLD" and int(conf.rstrip("%")) >= 40:
                razon = _leer_razon_hold(conf, umbral)
                linea += f"\n{DM}           → {razon}{Z}"
            return linea

        # ── Trade cerrado ──────────────────────────────────────────────────────
        # "Op #" descarta mensajes como "[APRENDIZAJE] N operaciones cerradas —
        # iniciando reentrenamiento..." (cerrada ⊂ cerradas) que no son cierres
        # de trade individuales y generaban un panel "LOSS — Op #? | PnL: ?".
        if "cerrada" in msg and "Op #" in msg:
            n = re.search(r"#(\d+)", msg)
            trade_id = n.group(1) if n else "?"
            pnl = re.search(r"PnL: ([+-][\d.]+)", msg)
            pnl_s = pnl.group(1) if pnl else "?"
            motivo = re.search(r"\| (\w[\w-]+) \|", msg)
            motivo_s = motivo.group(1) if motivo else ""
            win = pnl_s.startswith("+") if pnl_s != "?" else "WIN" in msg
            bg, icon = (BG_WIN, " WIN  ") if win else (BG_LOSS, " LOSS ")
            linea = f"{B}{bg}  [{t}]{icon}— Op #{trade_id} | PnL: {pnl_s}"
            if motivo_s:
                linea += f" | {motivo_s}"
            return linea + f"  {Z}"

        # ── Trade abierto ──────────────────────────────────────────────────────
        # Solo la línea real de apertura ("Op #77 abierta | BUY ..."), NO mensajes
        # que apenas contienen "abierta" como subcadena (p.ej. "Reconciliando
        # posiciones abiertas...") que mostraban un falso "Operacion abierta #?".
        m_ab = re.search(r"Op #(\d+) abierta", msg)
        if m_ab:
            return f"{C}  [{t}] ✓ Operacion abierta #{m_ab.group(1)}{Z}"

        # ── Vela nueva ─────────────────────────────────────────────────────────
        v = re.match(r"Vela nueva \| NQ: ([\d,]+\.?\d*)", msg)
        if v:
            return f"{G}  [{t}] ✓ Analizando mercado... NQ: {v.group(1)}{Z}"

        # ── Broker status (desde background_engine) ────────────────────────────
        if "IB Gateway conectado" in msg or "Broker conectado" in msg:
            _state["ib_estado"] = "CONECTADO"
            return f"{G}{B}  [{t}] ✅ Broker conectado — precio via broker{Z}"

        if "Modo simulado" in msg:
            _state["ib_estado"] = "SIMULADO"
            return f"{C}  [{t}] 🧪 Modo simulado — precio via yfinance, fills simulados{Z}"

        if "IB Gateway no disponible" in msg:
            return None  # ya manejado en WARNING

        # ── Watchdog status ────────────────────────────────────────────────────
        if "Watchdog" in msg:
            return f"{C}  [{t}] 🛡 {msg[:80]}{Z}"

        # ── Cooldown ObsidianContexto ──────────────────────────────────────────
        if "Cooldown ObsidianContexto" in msg:
            if "bloqueado" in msg:
                return f"{Y}  [{t}] ⏸ {msg[:90]}{Z}"
            if "liberado" in msg:
                return f"{G}  [{t}] ▶ Cooldown liberado — puede entrar de nuevo{Z}"

        # ── MacroAgent evento crítico ──────────────────────────────────────────
        if "evento crítico" in msg or "evento critico" in msg:
            return f"{R}  [{t}] 🔴 {msg[:90]}{Z}"
        if "umbral endurecido" in msg and "min" in msg:
            return f"{Y}  [{t}] ⚠ {msg[:80]}{Z}"

        # ── DayTypeAgent ──────────────────────────────────────────────────────
        if "DayTypeAgent:" in msg and "score=" in msg:
            day_type = re.search(r"DayTypeAgent: (\w+)", msg)
            score = re.search(r"score=(-?\d+)", msg)
            dt_s = day_type.group(1) if day_type else "?"
            sc_s = score.group(1) if score else "0"
            color = R if dt_s == "BAJISTA" else (G if dt_s == "ALCISTA" else DM)
            return f"{color}  [{t}] Día: {dt_s} (score={sc_s}){Z}"

        # ── Scheduler ─────────────────────────────────────────────────────────
        if "Scheduler iniciado" in msg:
            return f"{G}  [{t}] ✓ Motor activo — analizando cada 60s{Z}"

        # ── ATLAS PID ─────────────────────────────────────────────────────────
        if "ATLAS iniciado" in msg:
            pid = re.search(r"PID (\d+)", msg)
            pid_s = f" (PID {pid.group(1)})" if pid else ""
            _state["fin_semana_banner"] = False
            return f"{G}  [{t}] ✓ ATLAS iniciado{pid_s}{Z}"

        return None

    # ── Startup messages ──────────────────────────────────────────────────────
    if re.search(r"Verificando.*(internet|conexi)", line, re.I):
        return f"{G}  [{t}] ✓ Verificando conexion a internet...{Z}"
    if "Cargando agentes" in line:
        return f"{G}  [{t}] ✓ Cargando modelos de IA (puede tardar 30s)...{Z}"
    if re.match(r"^OK\s*$", line):
        return f"{G}  [{t}] ✓ Listo{Z}"
    if "Traceback" in line:
        return f"{R}  [{t}] ✗ ERROR CRITICO — ver storage/atlas.log{Z}"

    return None


# ── Countdown animado ──────────────────────────────────────────────────────────
def countdown(secs: int):
    sys.stdout.write(f"\n{Y}  ⚠ ATLAS se detuvo. Reiniciando en {secs}s...{Z}\n  ")
    sys.stdout.flush()
    for i in range(secs, 0, -1):
        sys.stdout.write(f"{Y}[{i}]{Z} ")
        sys.stdout.flush()
        time.sleep(1)
    print("\n")


# ── Header ────────────────────────────────────────────────────────────────────
def _imprimir_header():
    wd_status = _leer_watchdog_status()
    wd_ok = "no iniciado" not in wd_status and "ALERTA" not in wd_status
    wd_icon = f"{G}✓{Z}" if wd_ok else f"{Y}⚠{Z}"

    print(
        f"""
{G}{B}╔══════════════════════════════════════════╗
║        ATLAS — Motor Trading NQ          ║
║    Inteligencia Artificial Autónoma      ║
╚══════════════════════════════════════════╝{Z}
  Modo:       Paper Trading Autónomo
  Horario:    Lunes-Viernes 8:30am-3:00pm ET
  Watchdog:   {wd_icon} {DM}{wd_status[:50]}{Z}
  Presiona {Y}Ctrl+C{Z} para detener
{G}════════════════════════════════════════════{Z}
""",
        flush=True,
    )


# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    _enable_ansi()

    sys.path.insert(0, str(ROOT))
    from core.instance_guard import salir_si_ya_corriendo

    salir_si_ya_corriendo("atlas_launcher.py")

    python = str(ROOT / "venv" / "Scripts" / "python.exe")
    runner = str(ROOT / "core" / "atlas_runner.py")
    pid_file = ROOT / "storage" / "atlas.pid"

    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "TF_CPP_MIN_LOG_LEVEL": "3",
        "TF_ENABLE_ONEDNN_OPTS": "0",
        "PYTHONWARNINGS": "ignore",
    }

    os.system("cls" if sys.platform == "win32" else "clear")
    _imprimir_header()

    _ops_inicio = _check_open_trades()
    if _ops_inicio:
        _show_open_trades(_ops_inicio)
    _state["op"] = _ops_inicio[0] if _ops_inicio else None

    attempt = 0
    _ultimo_panel_ib = 0  # timestamp del último panel IB mostrado

    while True:
        attempt += 1
        if attempt > 1:
            print(f"\n{Y}  Intento #{attempt}{Z}\n", flush=True)
            _ops_restart = _check_open_trades()
            _state["op"] = _ops_restart[0] if _ops_restart else None
            _state["ib_estado"] = "DESCONOCIDO"

        proc = None
        try:
            proc = subprocess.Popen(
                [python, "-u", runner],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                cwd=str(ROOT),
                env=env,
            )

            _last_hour_check = datetime.now().hour
            in_traceback = False
            _prev_ib_estado = _state["ib_estado"]

            for raw in proc.stdout:
                # Check horario
                _hora = datetime.now().hour
                if _hora != _last_hour_check:
                    _last_hour_check = _hora
                    _ops_hora = _check_open_trades()
                    _state["op"] = _ops_hora[0] if _ops_hora else None
                    if _ops_hora:
                        _show_open_trades(_ops_hora)

                # Detectar cambio de estado IB para mostrar panel
                curr_ib = _state["ib_estado"]
                if curr_ib != _prev_ib_estado:
                    _prev_ib_estado = curr_ib
                    # El panel ya se muestra inline en format_line

                # Traceback
                if "Traceback (most recent call last)" in raw:
                    in_traceback = True
                    print(f"{R}  [{_t()}] ✗ ERROR CRITICO — ver storage/atlas.log{Z}", flush=True)
                    continue
                if in_traceback:
                    if raw.strip() and not raw.startswith(" ") and not raw.startswith("\t"):
                        in_traceback = False
                        err_txt = raw.strip()
                        if not _NOISE.search(err_txt):
                            print(f"{R}  [{_t()}] ✗ {err_txt[:70]}{Z}", flush=True)
                    continue

                formatted = format_line(raw)
                if formatted:
                    print(formatted, flush=True)

                # Actualizar cache de operación abierta. Releemos la DB (fuente
                # de verdad: fecha_cierre IS NULL) ante CUALQUIER señal de
                # apertura/cierre en vez de casar frases exactas — un cierre por
                # reconciliación dice "Trade #N cerrado", no "Op #N cerrada", y
                # dejaba el banner y el PnL flotante pegados con un trade ya
                # cerrado (caso OP#77).
                _low = raw.lower()
                if ("trade #" in _low or "op #" in _low) and (
                    "abiert" in _low
                    or "cerrad" in _low
                    or "reconciliaci" in _low
                    or "guardia" in _low
                ):
                    ops = _check_open_trades()
                    _state["op"] = ops[0] if ops else None

            proc.wait()

        except KeyboardInterrupt:
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if pid_file.exists():
                pid_file.unlink(missing_ok=True)
            print(f"\n{Y}  Deteniendo ATLAS...{Z}", flush=True)
            print(f"{G}  ATLAS detenido. Hasta la proxima.{Z}\n", flush=True)
            break

        if pid_file.exists():
            pid_file.unlink(missing_ok=True)

        try:
            countdown(10)
        except KeyboardInterrupt:
            print(f"\n{Y}  Reinicio cancelado. Saliendo.{Z}\n", flush=True)
            break


if __name__ == "__main__":
    main()
