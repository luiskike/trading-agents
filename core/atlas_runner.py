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
    """Importa y construye los agentes para verificar que no hay errores."""
    try:
        from agents.technical_agent  import TechnicalAgent
        from agents.prediction_agent import PredictionAgent
        from agents.risk_agent       import RiskAgent
        from agents.signal_agent     import SignalAgent
        TechnicalAgent()
        PredictionAgent()
        RiskAgent()
        SignalAgent()
        return True
    except Exception as exc:
        logging.error(f"Error al cargar agentes: {exc}")
        return False


def main():
    import os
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

    # 4. Job semanal: reporte cada domingo 8:00 AM Colombia (13:00 UTC)
    _add_weekly_report_job(engine)

    try:
        engine.start()          # bloqueante hasta Ctrl+C
    except (KeyboardInterrupt, SystemExit):
        print("\nDeteniendo ATLAS...")
        engine.stop()
        log.info("Motor detenido.")
        print("Motor detenido. Hasta la próxima.")
    finally:
        if pid_file.exists():
            pid_file.unlink(missing_ok=True)


def _add_weekly_report_job(engine):
    """Agrega job de reporte semanal al scheduler del motor."""
    import logging
    log = logging.getLogger("ATLAS")

    def _generar_reporte_semanal():
        try:
            from core.report_generator import ReportGenerator
            gen = ReportGenerator()
            ruta = gen.generate_weekly_report()
            log.info(f"Reporte semanal generado: {ruta}")
            try:
                from plyer import notification
                notification.notify(
                    title="ATLAS — Reporte semanal",
                    message=f"Reporte guardado en {ruta}",
                    timeout=10,
                )
            except Exception:
                pass
        except Exception as exc:
            log.error(f"Error generando reporte semanal: {exc}")
        try:
            from core.atlas_profesor import ATLASProfesor
            ATLASProfesor().generar_resumen_semanal()
        except Exception as exc:
            log.error(f"ATLASProfesor resumen semanal error: {exc}")

    try:
        engine._scheduler.add_job(
            _generar_reporte_semanal,
            trigger="cron",
            day_of_week="sun",
            hour=13,
            minute=0,
            id="reporte_semanal",
            replace_existing=True,
        )
        log.info("Job reporte semanal: domingos 13:00 UTC (8:00 AM Colombia).")
    except Exception as exc:
        log.warning(f"No se pudo agregar job de reporte semanal: {exc}")


if __name__ == "__main__":
    main()
