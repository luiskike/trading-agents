"""Interfaz de terminal amigable para ATLAS con auto-restart y filtrado de ruido."""
import sys
import os
import re
import time
import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

# Forzar UTF-8 en stdout antes de cualquier print (fix para Windows cp1252)
try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).parent.parent

# ── Colores ANSI ──────────────────────────────────────────────────────────────
G  = "\033[92m"   # verde
Y  = "\033[93m"   # amarillo
R  = "\033[91m"   # rojo
C  = "\033[96m"   # cyan
W  = "\033[97m"   # blanco brillante
DM = "\033[2m"    # dim
B  = "\033[1m"    # negrita
Z  = "\033[0m"    # reset
# Fondos para mensajes de cierre de operación
BG_WIN  = "\033[42m\033[30m"   # fondo verde, texto negro
BG_LOSS = "\033[41m\033[97m"   # fondo rojo,  texto blanco brillante

_state: dict = {"op": None}  # cache de la operacion abierta actual

# ── Operaciones abiertas ──────────────────────────────────────────────────────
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
        return [{"id": r[0], "dir": r[1], "entrada": r[2],
                 "stop": r[3], "take": r[4], "apertura": r[5]} for r in rows]
    except Exception:
        return []


def _elapsed(apertura: str) -> str:
    try:
        fecha = datetime.fromisoformat(apertura)
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - fecha
        h = int(delta.total_seconds() // 3600)
        m = int((delta.total_seconds() % 3600) // 60)
        return f"{h}h {m:02d}min" if h else f"{m}min"
    except Exception:
        return "?"


def _show_open_trades(trades: list):
    for t in trades:
        entrada = f"{t['entrada']:,.2f}" if t['entrada'] else "?"
        stop_s  = f"{int(t['stop']):,}" if t['stop'] else "N/A"
        take_s  = f"{int(t['take']):,}" if t['take'] else "N/A"
        elapsed = _elapsed(t['apertura']) if t['apertura'] else "?"
        dir_s   = t['dir'] or "?"
        ln2 = f"#{t['id']} | {dir_s} | Entrada: {entrada}"
        ln3 = f"Stop: {stop_s} | Take: {take_s}"
        ln4 = f"Abierta hace: {elapsed}"
        print(f"{Y}{B}╔══════════════════════════════════════╗")
        print(f"║  ⚠ OPERACION ABIERTA DETECTADA      ║")
        print(f"║  {ln2:<36}║")
        print(f"║  {ln3:<36}║")
        print(f"║  {ln4:<36}║")
        print(f"╚══════════════════════════════════════╝{Z}", flush=True)


HEADER = f"""
{G}{B}╔═══════════════════════════════════════╗
║         ATLAS — Trading NQ            ║
║     Motor de Inteligencia Artificial  ║
╚═══════════════════════════════════════╝{Z}
  Estado:     {C}Iniciando...{Z}
  Modo:       Paper Trading Autónomo
  Horario:    Lunes a Viernes 8:30am - 3:00pm
  Presiona {Y}Ctrl+C{Z} para detener ATLAS
{G}═══════════════════════════════════════════{Z}
"""

# ── Patrones de ruido a filtrar ───────────────────────────────────────────────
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
    r"Fase 8|"
    r"Motor de Trading Aut|"
    r"auto_trade: ya hay|"
    r"auto_trade: l.mite|"
    r"auto_trade: drawdown"
)

# ── Helpers ───────────────────────────────────────────────────────────────────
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
    pnl = (entrada - precio) * 2 if op["dir"] == "SELL" else (precio - entrada) * 2
    sign = "+" if pnl >= 0 else ""
    stop_dist = f"{abs(precio - op['stop']):.0f}pts" if op.get("stop") else "N/A"
    take_dist = f"{abs(precio - op['take']):.0f}pts" if op.get("take") else "N/A"

    # Trailing stop info (umbral 100 pts, igual que background_engine.py)
    ganancia_pts = (precio - entrada) if op["dir"] == "BUY" else (entrada - precio)
    stop_val = op.get("stop")
    trailing_movido = (
        stop_val is not None and (
            (op["dir"] == "BUY"  and stop_val > entrada) or
            (op["dir"] == "SELL" and stop_val < entrada)
        )
    )
    if trailing_movido:
        trailing_s = f"Trailing: {stop_val:,.0f}"
    elif ganancia_pts >= 100:
        trailing_s = "Trailing ACTIVO"
    else:
        faltan = max(0.0, 100.0 - ganancia_pts)
        trailing_s = f"Trailing en: {faltan:.0f}pts"

    return (f"📊 OP#{op['id']} {op['dir']} | PnL: {sign}${pnl:.2f} | "
            f"Stop: {stop_dist} | Take: {take_dist} | {trailing_s}")


def _leer_razon_hold(conf_str: str, umbral_str: str) -> str:
    """Devuelve la razón principal por la que ATLAS mantuvo HOLD este ciclo."""
    conf   = int(conf_str.rstrip("%"))
    umbral = int(umbral_str.rstrip("%"))

    # P1: confianza insuficiente (no llega al umbral)
    if conf < umbral:
        return f"Confianza bajo umbral ({conf_str} < {umbral_str})"

    # Para el resto necesitamos el output del SignalAgent
    try:
        db  = ROOT / "storage" / "trading.db"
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

    score       = float(d.get("razon_tecnica",    0.0))
    prob        = float(d.get("razon_predictiva", 0.5))
    votos       = d.get("votos", {})
    tend_1h     = d.get("tendencia_1h",      "")
    tend_cons   = d.get("tendencia_consenso","")
    tend_fuerza = float(d.get("tendencia_fuerza", 0.0))
    conf_vol    = d.get("confirmacion_volumen", "")
    vol_rel     = float(d.get("volumen_relativo", 1.0))

    # Inferir candidato original por la dirección que apuntaban score y LSTM
    if   score > 0 and prob >= 0.5:  candidato = "BUY"
    elif score < 0 and prob <= 0.5:  candidato = "SELL"
    else:                             candidato = None

    # P2: VolumenAgent bloqueó
    if conf_vol == "BAJISTA_FUERTE" and candidato == "BUY":
        return f"Volumen bajista confirmado (x{vol_rel:.1f} promedio)"

    # P3: TendenciaAgent bloqueó o subió umbral
    if tend_fuerza > 0.5 and tend_cons in ("BAJISTA", "ALCISTA"):
        if (candidato == "BUY"  and tend_cons == "BAJISTA") or \
           (candidato == "SELL" and tend_cons == "ALCISTA"):
            detalle = "bloqueó" if tend_fuerza > 0.7 else "umbral +30%"
            return f"Tendencia {tend_1h} {tend_cons} (fuerza {tend_fuerza:.1f}) — {detalle}"

    # P4: ninguna estrategia vota a favor del candidato
    if candidato and votos:
        a_favor = sum(1 for v in votos.values() if v.get("signal") == candidato)
        if a_favor == 0:
            return f"Consenso 0/{len(votos)} votos {candidato}"

    # P5: score técnico contradice la dirección
    if score > 0.3 and candidato == "SELL":
        return f"Score técnico alcista ({score:+.2f}) contradice SELL"
    if score < -0.3 and candidato == "BUY":
        return f"Score técnico bajista ({score:+.2f}) contradice BUY"

    # P6: sin dirección candidata (score y LSTM neutros)
    if candidato is None:
        return "Score y LSTM neutros — sin dirección candidata"

    return f"Confianza {conf_str} (sin señal direccional)"


def format_line(raw: str) -> str | None:
    """Convierte una linea raw de atlas_runner en un mensaje limpio con color."""
    line = raw.rstrip()
    if not line:
        return None
    if _NOISE.search(line):
        return None

    t = _t()

    # ── Formato logger: "HH:MM:SS [LEVEL] mensaje" ───────────────────────────
    m_info = re.match(r"^\d{2}:\d{2}:\d{2} \[INFO\] (.+)$", line)
    m_warn = re.match(r"^\d{2}:\d{2}:\d{2} \[WARNING\] (.+)$", line)
    m_err  = re.match(r"^\d{2}:\d{2}:\d{2} \[ERROR\] (.+)$", line)

    if m_warn:
        txt = m_warn.group(1)
        if _NOISE.search(txt):
            return None
        if "IB Gateway no disponible" in txt:
            return f"{Y}{B}  [{t}] ⚠ IB Gateway no disponible — usando yfinance{Z}"
        return f"{Y}  [{t}] ⚠ {txt[:80]}{Z}"

    if m_err:
        return f"{R}  [{t}] ✗ ERROR: {m_err.group(1)[:80]}{Z}"

    if m_info:
        msg = m_info.group(1)

        # Ciclo con precio, confianza, umbral y decision de entrada
        c = re.match(
            r"Ciclo: NQ ([\d,]+\.?\d*) \| (\w+) (\d+%) / (\d+%) umbral(.*)",
            msg,
        )
        if c:
            precio, senal, conf, umbral, sufijo_raw = (
                c.group(1), c.group(2), c.group(3), c.group(4), c.group(5) or ""
            )
            entrando = "ENTRANDO" in sufijo_raw

            # Tendencia en sufijo (ej: " | Tend1h: BAJISTA ← alerta")
            tend_part = ""
            m_tend = re.search(r"(Tend\w+: \w+)", sufijo_raw)
            if m_tend:
                es_alerta = "← alerta" in sufijo_raw or "<- alerta" in sufijo_raw
                tend_part = (
                    f"  {R if es_alerta else Y}"
                    f"{m_tend.group(1)}"
                    f"{'  ⚠' if es_alerta else ''}"
                    f"{Z}"
                )

            op_suffix = ""
            op = _state["op"]
            if op:
                try:
                    op_suffix = f"{Z}{C}  " + _pnl_flotante(float(precio.replace(",", "")), op)
                except Exception:
                    pass
            if senal in ("BUY", "SELL") and entrando:
                return (
                    f"{C}{B}  [{t}] ★ Analizando... NQ: {precio} | "
                    f"Confianza: {conf} / {umbral} umbral | {senal} → ENTRANDO{tend_part}{op_suffix}{Z}"
                )

            linea = (
                f"{G}  [{t}] ✓ Analizando... NQ: {precio} | "
                f"Confianza: {conf} / {umbral} umbral | {senal}{tend_part}{op_suffix}{Z}"
            )
            # Razón del HOLD — solo cuando confianza >= 40% para no saturar el log
            if senal == "HOLD" and int(conf.rstrip("%")) >= 40:
                razon = _leer_razon_hold(conf, umbral)
                linea += f"\n{DM}           → Razón: {razon}{Z}"
            return linea

        # Trade abierto: "Op #N abierta | BUY 74% | ..."
        if "abierta" in msg:
            n = re.search(r"#(\d+)", msg)
            trade_id = n.group(1) if n else "?"
            return f"{C}  [{t}] ✓ Operacion abierta #{trade_id}{Z}"

        # Trade cerrado: "Op #N cerrada | {motivo} | PnL: +X.XX | ..."
        if "cerrada" in msg:
            n = re.search(r"#(\d+)", msg)
            trade_id = n.group(1) if n else "?"
            pnl = re.search(r"PnL: ([+-][\d.]+)", msg)
            pnl_s = pnl.group(1) if pnl else "?"
            win = pnl_s.startswith("+") if pnl_s != "?" else "WIN" in msg
            bg, icon = (BG_WIN, " WIN  ") if win else (BG_LOSS, " LOSS ")
            return f"{B}{bg}  [{t}]{icon}— Operacion #{trade_id} | PnL: {pnl_s}  {Z}"

        # Vela nueva (fallback cuando no hay linea Ciclo todavia)
        v = re.match(r"Vela nueva \| NQ: ([\d,]+\.?\d*)", msg)
        if v:
            return f"{G}  [{t}] ✓ Analizando mercado... NQ: {v.group(1)}{Z}"

        # IB Gateway status
        if "IB Gateway conectado" in msg:
            return f"{G}{B}  [{t}] ✅ IB Gateway conectado — precio via IB{Z}"

        # Scheduler arranc
        if "Scheduler iniciado" in msg:
            return f"{G}  [{t}] ✓ Motor activo — analizando cada 60s{Z}"

        # ATLAS PID
        if "ATLAS iniciado" in msg:
            pid = re.search(r"PID (\d+)", msg)
            pid_s = f" (PID {pid.group(1)})" if pid else ""
            return f"{G}  [{t}] ✓ ATLAS iniciado{pid_s}{Z}"

        return None  # ignorar otros INFO

    # ── Mensajes de startup sin formato logger ────────────────────────────────
    if re.search(r"Verificando.*(internet|conexi)", line, re.I):
        return f"{G}  [{t}] ✓ Verificando conexion a internet...{Z}"
    if "Cargando agentes" in line:
        return f"{G}  [{t}] ✓ Cargando modelos de IA (puede tardar 30s)...{Z}"
    if re.match(r"^OK\s*$", line):
        return f"{G}  [{t}] ✓ Listo{Z}"

    # Traceback
    if "Traceback" in line:
        return f"{R}  [{t}] ✗ ERROR CRITICO — ver storage/atlas.log{Z}"

    return None  # filtrar todo lo demas


# ── Countdown animado ─────────────────────────────────────────────────────────
def countdown(secs: int):
    sys.stdout.write(
        f"\n{Y}  ⚠ ATLAS se detuvo. Reiniciando en {secs} segundos...{Z}\n  "
    )
    sys.stdout.flush()
    for i in range(secs, 0, -1):
        sys.stdout.write(f"{Y}[{i}]{Z} ")
        sys.stdout.flush()
        time.sleep(1)
    print("\n")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    _enable_ansi()

    python   = str(ROOT / "venv" / "Scripts" / "python.exe")
    runner   = str(ROOT / "core" / "atlas_runner.py")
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
    print(HEADER, flush=True)

    # Aviso de operaciones abiertas al arrancar
    _ops_inicio = _check_open_trades()
    if _ops_inicio:
        _show_open_trades(_ops_inicio)
    _state["op"] = _ops_inicio[0] if _ops_inicio else None

    attempt = 0
    while True:
        attempt += 1
        if attempt > 1:
            print(f"\n{Y}  Intento #{attempt}{Z}\n", flush=True)
            _ops_restart = _check_open_trades()
            _state["op"] = _ops_restart[0] if _ops_restart else None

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
            for raw in proc.stdout:
                # Aviso horario de operacion abierta (1x por hora)
                _hora = datetime.now().hour
                if _hora != _last_hour_check:
                    _last_hour_check = _hora
                    _ops_hora = _check_open_trades()
                    _state["op"] = _ops_hora[0] if _ops_hora else None
                    if _ops_hora:
                        _show_open_trades(_ops_hora)

                # Suprimir lineas de Traceback
                if "Traceback (most recent call last)" in raw:
                    in_traceback = True
                    print(f"{R}  [{_t()}] ✗ ERROR CRITICO — ver storage/atlas.log{Z}",
                          flush=True)
                    continue
                if in_traceback:
                    if raw.strip() and not raw.startswith(" ") and not raw.startswith("\t"):
                        in_traceback = False
                        print(f"{R}  [{_t()}] ✗ {raw.strip()[:70]}{Z}", flush=True)
                    continue

                formatted = format_line(raw)
                if formatted:
                    print(formatted, flush=True)
                # Actualizar cache al abrir/cerrar operacion
                if "Op #" in raw and "abierta" in raw:
                    ops = _check_open_trades()
                    _state["op"] = ops[0] if ops else None
                elif "Op #" in raw and "cerrada" in raw:
                    _state["op"] = None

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

        # Limpiar PID huerfano
        if pid_file.exists():
            pid_file.unlink(missing_ok=True)

        # Countdown y auto-restart
        try:
            countdown(10)
        except KeyboardInterrupt:
            print(f"\n{Y}  Reinicio cancelado. Saliendo.{Z}\n", flush=True)
            break


if __name__ == "__main__":
    main()
