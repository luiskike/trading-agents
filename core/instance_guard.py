"""Guard de instancia única para los procesos de ATLAS.

El 2026-06-10 se detectaron 4 `atlas_runner.py` (mas sus watchdog/launcher)
corriendo simultaneamente — dos generaciones distintas, cada una arrancada
con el python del venv y con el Python global del sistema. Esto duplicaba
cada ciclo (heartbeat, agent_outputs, posibles trades) y corrompia
config.yaml (escrituras concurrentes del TrailingExperimentador).

Esta funcion se llama al inicio de atlas_watchdog.py, atlas_launcher.py y
atlas_runner.py: si ya existe OTRO proceso python.exe (de cualquier
interprete) ejecutando el mismo script, este proceso se cierra de inmediato.
"""

import os
import subprocess
import sys


def salir_si_ya_corriendo(nombre_script: str) -> None:
    """Si otro proceso python ya está ejecutando `nombre_script`, termina éste.

    En Windows, `venv\\Scripts\\python.exe` es un stub ("venvlauncher") que
    arranca el intérprete base (Python312 global) como proceso HIJO y le
    pasa los mismos argumentos — por lo que cada script real aparece DOS
    veces en la lista de procesos (el stub y el intérprete real), ambos con
    el mismo `nombre_script` en su commandline. Por eso se excluye también
    al proceso padre (`os.getppid()`): es el stub que nos lanzó, no una
    instancia duplicada.
    """
    try:
        result = subprocess.run(
            [
                "wmic",
                "process",
                "where",
                "name='python.exe'",
                "get",
                "processid,commandline",
                "/format:csv",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        return  # si wmic falla, no bloquear el arranque

    propio = os.getpid()
    padre = os.getppid()
    duplicados = []
    for linea in result.stdout.splitlines():
        if nombre_script.lower() not in linea.lower():
            continue
        partes = linea.strip().split(",")
        try:
            pid = int(partes[-1])
        except (ValueError, IndexError):
            continue
        if pid != propio and pid != padre:
            duplicados.append(pid)

    if duplicados:
        print(
            f"[instance_guard] Ya hay {len(duplicados)} instancia(s) de "
            f"{nombre_script} corriendo (PID {duplicados}) — cerrando este "
            f"proceso (PID {propio}) para evitar duplicados.",
            flush=True,
        )
        sys.exit(0)
