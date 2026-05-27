"""Interfaz de terminal amigable para ATLAS con auto-restart y filtrado de ruido."""
import sys
import os
import re
import time
import subprocess
from datetime import datetime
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
        return f"{Y}  [{t}] ⚠ {txt[:80]}{Z}"

    if m_err:
        return f"{R}  [{t}] ✗ ERROR: {m_err.group(1)[:80]}{Z}"

    if m_info:
        msg = m_info.group(1)

        # Ciclo con precio, confianza, umbral y decision de entrada
        c = re.match(
            r"Ciclo: NQ ([\d,]+\.?\d*) \| (\w+) (\d+%) / (\d+%) umbral(?: \| (ENTRANDO))?",
            msg,
        )
        if c:
            precio, senal, conf, umbral, entrando = (
                c.group(1), c.group(2), c.group(3), c.group(4), c.group(5)
            )
            if senal in ("BUY", "SELL") and entrando:
                return (
                    f"{C}{B}  [{t}] ★ Analizando... NQ: {precio} | "
                    f"Confianza: {conf} / {umbral} umbral | {senal} → {entrando}{Z}"
                )
            return (
                f"{G}  [{t}] ✓ Analizando... NQ: {precio} | "
                f"Confianza: {conf} / {umbral} umbral | {senal}{Z}"
            )

        # Trade abierto: "Op #N abierta | BUY 74% | ..."
        if "abierta" in msg:
            n = re.search(r"#(\d+)", msg)
            trade_id = n.group(1) if n else "?"
            return f"{C}  [{t}] ✓ Operacion abierta #{trade_id}{Z}"

        # Trade cerrado: "Op #N cerrada | WIN | PnL: +X.XX | ..."
        if "cerrada" in msg:
            n = re.search(r"#(\d+)", msg)
            trade_id = n.group(1) if n else "?"
            pnl = re.search(r"PnL: ([+-][\d.]+)", msg)
            pnl_s = pnl.group(1) if pnl else "?"
            win = "WIN" in msg
            col, icon = (G, "✓ WIN") if win else (R, "✗ LOSS")
            return f"{col}{B}  [{t}] {icon} — Operacion #{trade_id} | PnL: {pnl_s}{Z}"

        # Vela nueva (fallback cuando no hay linea Ciclo todavia)
        v = re.match(r"Vela nueva \| NQ: ([\d,]+\.?\d*)", msg)
        if v:
            return f"{G}  [{t}] ✓ Analizando mercado... NQ: {v.group(1)}{Z}"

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

    attempt = 0
    while True:
        attempt += 1
        if attempt > 1:
            print(f"\n{Y}  Intento #{attempt}{Z}\n", flush=True)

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

            in_traceback = False
            for raw in proc.stdout:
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
