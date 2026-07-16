"""Guard de instancia única para los procesos de ATLAS.

El 2026-06-10 se detectaron 4 `atlas_runner.py` (mas sus watchdog/launcher)
corriendo simultaneamente — dos generaciones distintas, cada una arrancada
con el python del venv y con el Python global del sistema. Esto duplicaba
cada ciclo (heartbeat, agent_outputs, posibles trades) y corrompia
config.yaml (escrituras concurrentes del TrailingExperimentador).

Esta funcion se llama al inicio de atlas_watchdog.py, atlas_launcher.py y
atlas_runner.py: si ya existe OTRO proceso ejecutando el mismo script, este
proceso se cierra de inmediato.

Mecanismo (2026-07-15): un NAMED MUTEX del kernel de Windows en el namespace
de sesion (`Local\\`), NO `wmic`. El diseño anterior enumeraba procesos con
`wmic process ... get commandline`; `wmic.exe` se cuelga cuando el repositorio
WMI se atasca — esa MISMA dependencia, sin timeout en start_atlas.bat, dejo el
motor caido ~1 dia el 2026-07-14 (ver [[project_bugs_fixed]]). El mutex:
  - no toca WMI (no se cuelga),
  - no depende de PIDs (inmune al reciclaje de PID que enredaba al enfoque
    por PID-file),
  - el SO lo libera SOLO cuando el proceso dueño muere → sin locks obsoletos
    que limpiar tras un kill duro,
  - usa solo `ctypes` (stdlib): sin dependencias nuevas.

Namespace `Local\\` (de sesion): la tarea ATLAS-AutoStart corre
Interactive/Limited y todo el arbol (watchdog/launcher/runner) nace del mismo
start_atlas.bat en la sesion interactiva, asi que un mutex de sesion los cubre
a todos y NO exige el privilegio SeCreateGlobalPrivilege (que un usuario
Limited no tiene). El stub `venv\\Scripts\\python.exe` no ejecuta este codigo
(solo re-lanza al interprete base, que es quien corre el script y crea el
mutex una sola vez) — por eso, a diferencia del enfoque wmic, aqui NO hay que
excluir al proceso padre.
"""

import os
import sys

# Win32: CreateMutex devuelve un handle al objeto EXISTENTE y pone este
# last-error cuando el mutex con ese nombre ya existia (otra instancia viva).
ERROR_ALREADY_EXISTS = 183

# Los handles se guardan a nivel de modulo para que sigan ABIERTOS toda la vida
# del proceso: si el handle se cerrara (GC), el SO destruiria el objeto con
# nombre y se perderia la exclusion mutua.
_mutex_handles: list = []


def salir_si_ya_corriendo(nombre_script: str) -> None:
    """Si otro proceso ya ejecuta `nombre_script`, termina éste (`sys.exit(0)`).

    Crea/abre un named mutex `Local\\ATLAS_SINGLE_<script>`. Si el mutex ya
    existia (otra instancia viva lo mantiene abierto), este proceso se cierra.
    Sesgo a DISPONIBILIDAD: ante cualquier fallo del mecanismo, NO bloquea el
    arranque (igual que el diseño viejo, que ante un fallo de wmic seguia
    adelante) — es preferible arriesgar un duplicado raro que dejar el motor
    sin arrancar.
    """
    if sys.platform != "win32":
        return  # mecanismo Windows-only; ATLAS corre en Windows

    try:
        import ctypes
        from ctypes import wintypes

        seguro = nombre_script.replace("\\", "_").replace("/", "_").replace(" ", "_")
        nombre_mutex = "Local\\ATLAS_SINGLE_" + seguro

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]

        handle = kernel32.CreateMutexW(None, False, nombre_mutex)
        err = ctypes.get_last_error()  # leer INMEDIATAMENTE tras la llamada
    except Exception:
        return  # no bloquear el arranque si ctypes/Win32 falla

    if not handle:
        return  # no se pudo crear el mutex: seguir (sesgo a correr)

    if err == ERROR_ALREADY_EXISTS:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass
        print(
            f"[instance_guard] Ya hay otra instancia de {nombre_script} corriendo "
            f"— cerrando este proceso (PID {os.getpid()}) para evitar duplicados.",
            flush=True,
        )
        sys.exit(0)

    # Primera instancia: conservar el handle abierto toda la vida del proceso.
    # El SO lo liberara al morir → la siguiente instancia podra arrancar.
    _mutex_handles.append(handle)
