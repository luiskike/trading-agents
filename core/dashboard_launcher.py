"""Lanzador del dashboard ATLAS con interfaz amigable y filtrado de output."""
import sys
import os
import re
import time
import threading
import subprocess
from datetime import datetime
from pathlib import Path

# UTF-8 en stdout antes de cualquier print
try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).parent.parent

# ── ANSI colors ───────────────────────────────────────────────────────────────
G  = "\033[92m"   # verde
Y  = "\033[93m"   # amarillo
R  = "\033[91m"   # rojo
C  = "\033[96m"   # cyan
B  = "\033[1m"    # negrita
Z  = "\033[0m"    # reset

HEADER = f"""
{C}{B}╔═══════════════════════════════════════╗
║       ATLAS — Dashboard Web           ║
║    Abriendo en tu navegador...        ║
╚═══════════════════════════════════════╝{Z}
  URL:        {C}http://localhost:8501{Z}
  Presiona {Y}Ctrl+C{Z} para detener el dashboard
{C}═══════════════════════════════════════════{Z}
"""

# ── Filtros de ruido de Streamlit ─────────────────────────────────────────────
_NOISE = re.compile(
    r"use_container_width|"
    r"will be removed after|"
    r"Please replace|"
    r"You can now view|"
    r"Network URL:|"
    r"External URL:|"
    r"For better performance|"
    r"oneDNN|TensorFlow|compile_metrics|"
    r"Compiled the loaded model|"
    r"^\s*$"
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


def format_streamlit_line(raw: str) -> str | None:
    line = raw.rstrip()
    if not line or _NOISE.search(line):
        return None

    t = _t()

    # Servidor listo
    if "Uvicorn server started" in line or "server started" in line.lower():
        return f"{C}  [{t}] ✓ Servidor listo en http://localhost:8501{Z}"

    # URL local (confirmación)
    if "Local URL:" in line:
        return f"{G}  [{t}] ✓ Dashboard disponible — abriendo navegador...{Z}"

    # Errores
    if re.search(r"\bError\b|\bTraceback\b", line):
        return f"{R}  [{t}] ✗ {line.strip()[:90]}{Z}"

    # Advertencias no filtradas
    if re.search(r"\bWarning\b|\bWARNING\b", line):
        return f"{Y}  [{t}] ⚠ {line.strip()[:90]}{Z}"

    return None  # ignorar todo lo demás


def _open_browser(url: str, delay: float):
    """Abre el navegador después de delay segundos."""
    time.sleep(delay)
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        subprocess.Popen(["cmd", "/c", "start", url])


def main():
    _enable_ansi()

    python = str(ROOT / "venv" / "Scripts" / "python.exe")

    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONWARNINGS": "ignore",
        "TF_CPP_MIN_LOG_LEVEL": "3",
        "TF_ENABLE_ONEDNN_OPTS": "0",
    }

    os.system("cls" if sys.platform == "win32" else "clear")
    print(HEADER, flush=True)

    # Abrir navegador en hilo separado después de 3 segundos
    threading.Thread(
        target=_open_browser,
        args=("http://localhost:8501", 3.0),
        daemon=True,
    ).start()

    print(f"{C}  Iniciando Streamlit...{Z}", flush=True)
    print(f"{C}  ─────────────────────────────────────────{Z}", flush=True)

    proc = None
    try:
        proc = subprocess.Popen(
            [python, "-m", "streamlit", "run", "app.py",
             "--server.headless", "true"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=str(ROOT),
            env=env,
        )

        for raw in proc.stdout:
            formatted = format_streamlit_line(raw)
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
        print(f"\n{Y}  Dashboard detenido. Hasta la proxima.{Z}\n", flush=True)


if __name__ == "__main__":
    main()
