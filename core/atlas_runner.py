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
    fmt = "%(asctime)s [%(levelname)s] %(message)s"
    datefmt = "%H:%M:%S"
    logging.basicConfig(level=logging.INFO, format=fmt, datefmt=datefmt)
    # Silenciar logs ruidosos de terceros
    for lib in ("apscheduler", "yfinance", "peewee", "urllib3"):
        logging.getLogger(lib).setLevel(logging.WARNING)


def _check_internet() -> bool:
    import socket
    try:
        socket.setdefaulttimeout(5)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("8.8.8.8", 53))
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
    _setup_logging()
    log = logging.getLogger("ATLAS")

    print(BANNER)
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
        print("Motor detenido. Hasta la próxima.")


def _add_weekly_report_job(engine):
    """Agrega job de reporte semanal al scheduler del motor."""
    import logging
    log = logging.getLogger("ATLAS")

    def _generar_reporte_semanal():
        try:
            from core.report_generator import ReportGenerator
            from core.notifier import notify_signal
            gen = ReportGenerator()
            ruta = gen.generate_weekly_report()
            log.info(f"Reporte semanal generado: {ruta}")
            # Notificación desktop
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
