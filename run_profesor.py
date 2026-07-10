"""Entry point del ejecutable del Profesor ATLAS (empaquetado con PyInstaller).

La app está acoplada a los datos vivos del repo (storage/trading.db, .env). Cuando corre
congelada (.exe), `Path(__file__)` apunta dentro del bundle, así que fijamos `ATLAS_HOME`
al repo real (donde el motor escribe la DB) para que todo resuelva a los datos vivos.
Sin congelar, no toca nada y la app funciona como con `python -m ui.profesor_app`.
"""

import os
import sys
from pathlib import Path


def _resolver_atlas_home() -> None:
    if os.environ.get("ATLAS_HOME"):
        return  # respeta una configuración explícita del usuario
    if not getattr(sys, "frozen", False):
        return  # ejecución normal: cada módulo usa Path(__file__) como siempre
    candidatos = [Path(sys.executable).parent, Path(r"C:\trading-agents")]
    for c in candidatos:
        if (c / "storage" / "trading.db").exists() or (c / ".env").exists():
            os.environ["ATLAS_HOME"] = str(c)
            return
    os.environ["ATLAS_HOME"] = r"C:\trading-agents"  # último recurso


def main() -> None:
    _resolver_atlas_home()
    from ui.profesor_app import main as app_main

    app_main()


if __name__ == "__main__":
    main()
