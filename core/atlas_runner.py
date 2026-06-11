"""Punto de entrada del motor ATLAS. Ejecutar: python core/atlas_runner.py"""
import sys
import logging
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

BANNER = r"""
 █████╗ ████████╗██╗      █████╗ ███████╗
██╔══██╗╚══██╔══╝██║     ██╔══██╗██╔════╝
███████║   ██║   ██║     ███████║███████╗
██╔══██║   ██║   ██║     ██╔══██║╚════██║
██║  ██║   ██║   ███████╗██║  ██║███████║
╚═╝  ╚═╝   ╚═╝   ╚══════╝╚═╝  ╚═╝╚══════╝
  Motor de Trading Autónomo NQ — Fase 8A
"""


def _setup_logging():
    import os
    log_path = Path(__file__).parent.parent / "storage" / "atlas.log"
    log_path.parent.mkdir(exist_ok=True)

    fmt = "%(asctime)s [%(levelname)s] %(message)s"
    datefmt = "%H:%M:%S"

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    handlers = [file_handler]

    # Añadir consola solo si hay terminal disponible (python.exe, no pythonw.exe)
    try:
        if sys.stdout is not None and sys.stdout.fileno() >= 0:
            handlers.append(logging.StreamHandler(sys.stdout))
    except Exception:
        pass

    logging.basicConfig(level=logging.INFO, format=fmt, datefmt=datefmt,
                        handlers=handlers, force=True)

    # Redirigir print() al log cuando no hay consola (pythonw)
    if sys.stdout is None or getattr(sys.stdout, 'fileno', None) is None:
        sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stdout

    for lib in ("apscheduler", "yfinance", "peewee", "urllib3"):
        logging.getLogger(lib).setLevel(logging.WARNING)


def _check_internet() -> bool:
    import socket
    try:
        socket.setdefaulttimeout(5)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.connect(("8.8.8.8", 53))
        return True
    except OSError:
        return False


def _verificar_agentes() -> bool:
    """Verifica que los módulos de agentes se pueden importar sin instanciarlos."""
    try:
        from agents.technical_agent  import TechnicalAgent   # noqa: F401
        from agents.prediction_agent import PredictionAgent  # noqa: F401
        from agents.risk_agent       import RiskAgent        # noqa: F401
        from agents.signal_agent     import SignalAgent      # noqa: F401
        return True
    except Exception as exc:
        logging.error(f"Error al importar agentes: {exc}")
        return False


def main():
    import os
    from core.instance_guard import salir_si_ya_corriendo
    salir_si_ya_corriendo("atlas_runner.py")

    _setup_logging()
    log = logging.getLogger("ATLAS")

    # Guardar PID para que stop_atlas.bat pueda detener el proceso
    pid_file = Path(__file__).parent.parent / "storage" / "atlas.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    log.info(f"ATLAS iniciado — PID {os.getpid()}")

    try:
        print(BANNER)
        print("=" * 55)
    except UnicodeEncodeError:
        print("ATLAS — Motor de Trading Autonomo NQ")
        print("=" * 55)

    # 1. Verificar internet
    print("Verificando conexión a internet...", end=" ")
    if not _check_internet():
        print("SIN CONEXIÓN")
        sys.exit(1)
    print("OK")

    # 2. Verificar agentes
    print("Cargando agentes...", end=" ")
    if not _verificar_agentes():
        print("ERROR")
        sys.exit(1)
    print("OK")

    print("=" * 55)
    print("Motor iniciado. Presiona Ctrl+C para detener.\n")

    # 3. Iniciar motor
    from core.background_engine import BackgroundEngine
    engine = BackgroundEngine()

    try:
        engine.start()          # bloqueante hasta Ctrl+C
    except (KeyboardInterrupt, SystemExit):
        print("\nDeteniendo ATLAS...")
        engine.stop()
        log.info("Motor detenido.")
        print("Motor detenido. Hasta la próxima.")
    except Exception:
        log.exception("ATLAS terminó por una excepción no controlada en engine.start()")
        raise
    finally:
        if pid_file.exists():
            pid_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
