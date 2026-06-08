"""backup_atlas — copia de seguridad diaria de la base de datos y el modelo LSTM.

Copia `storage/trading.db` y `models/lstm_nq.keras` (si existen) a
`storage/backups/<YYYY-MM-DD>/`, y borra carpetas de backup con más de
RETENCION_DIAS días para no llenar el disco.

Uso manual:  venv\\Scripts\\python.exe tools\\backup_atlas.py
Programado:  ejecutado a diario por el scheduler del motor (ver background_engine.py)
"""
import logging
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

logger = logging.getLogger("ATLAS")

BASE          = Path(__file__).parent.parent
DB_PATH       = BASE / "storage" / "trading.db"
MODEL_PATH    = BASE / "models" / "lstm_nq.keras"
BACKUPS_DIR   = BASE / "storage" / "backups"
RETENCION_DIAS = 30


def ejecutar_backup() -> Path | None:
    """Copia DB + modelo a storage/backups/<fecha>/. Retorna la carpeta creada."""
    hoy = datetime.now().strftime("%Y-%m-%d")
    destino = BACKUPS_DIR / hoy
    destino.mkdir(parents=True, exist_ok=True)

    copiados = []
    for origen in (DB_PATH, MODEL_PATH):
        if origen.exists():
            shutil.copy2(origen, destino / origen.name)
            copiados.append(origen.name)

    if copiados:
        logger.info("backup_atlas: copiado %s → %s", ", ".join(copiados), destino)
    else:
        logger.warning("backup_atlas: no se encontró ni DB ni modelo para copiar")

    _limpiar_backups_viejos()
    return destino if copiados else None


def _limpiar_backups_viejos():
    if not BACKUPS_DIR.exists():
        return
    limite = datetime.now() - timedelta(days=RETENCION_DIAS)
    for carpeta in BACKUPS_DIR.iterdir():
        if not carpeta.is_dir():
            continue
        try:
            fecha = datetime.strptime(carpeta.name, "%Y-%m-%d")
        except ValueError:
            continue
        if fecha < limite:
            shutil.rmtree(carpeta, ignore_errors=True)
            logger.info("backup_atlas: eliminado backup viejo %s", carpeta.name)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    destino = ejecutar_backup()
    if destino:
        print(f"Backup completado en: {destino}")
        for f in destino.iterdir():
            print(f"  {f.name}  ({f.stat().st_size:,} bytes)")
    else:
        print("No se copió nada — revisar rutas de DB/modelo.")
