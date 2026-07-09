"""
ATLAS Watchdog — guardian autónomo del motor de trading.

Corre en proceso separado (arrancado por start_atlas.bat).
Chequea la salud de ATLAS cada 60 segundos y lo reinicia si detecta:
  1. PID muerto (crash inesperado no capturado por el bat)
  2. Heartbeat SQLite > 5 min sin actualizar (motor congelado)
  3. 3+ warnings "max running instances" en últimos 3 min (scheduler bloqueado)

En caso de fallo: mata el proceso viejo → espera 12s → arranca instancia nueva.
Límite: máximo 5 reinicios por hora para evitar loops infinitos.
Estado visible en storage/watchdog.log y storage/watchdog_status.txt.
"""

import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.telegram_notifier import alertar_ib_desconectado, alertar_reinicio

# ── Rutas ─────────────────────────────────────────────────────────────────────
BASE = Path(__file__).parent.parent
VENV_PYTHON = BASE / "venv" / "Scripts" / "python.exe"
LAUNCHER = BASE / "core" / "atlas_launcher.py"
PID_FILE = BASE / "storage" / "atlas.pid"
LOG_FILE = BASE / "storage" / "atlas.log"
WATCHDOG_LOG = BASE / "storage" / "watchdog.log"
STATUS_FILE = BASE / "storage" / "watchdog_status.txt"
STATE_FILE = BASE / "storage" / "watchdog_state.json"
DB_FILE = BASE / "storage" / "trading.db"

# ── Umbrales ──────────────────────────────────────────────────────────────────
CHECK_INTERVAL_S = 60  # chequear cada 60s
IB_DISCONNECT_ALERT_S = (
    180  # 3 min de IB desconectado seguido → alertar (no reiniciar, IB reconecta solo)
)
MAX_HEARTBEAT_AGE_S = 300  # 5 min sin heartbeat = congelado
COLD_START_AGE_S = 3600  # heartbeat > 1h = PC estuvo apagado (arranque frío), no cuelgue real
INSTANCES_WINDOW_S = 180  # ventana para contar warnings
INSTANCES_THRESHOLD = 3  # nº de warnings para detectar bloqueo
MAX_RESTARTS_PER_HOUR = 5  # evitar loop de reinicios
RESTART_WAIT_S = 20  # esperar antes de arrancar (IB libera conexión en ~15s)
STARTUP_GRACE_S = 90  # tiempo de gracia tras reinicio (no chequear)

# ── Logger ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    filename=str(WATCHDOG_LOG),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("Watchdog")
_console = logging.StreamHandler(sys.stdout)
_console.setFormatter(logging.Formatter("%(asctime)s [Watchdog] %(message)s", "%H:%M:%S"))
log.addHandler(_console)


# ── Estado persistente ────────────────────────────────────────────────────────


def _cargar_estado() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"reinicios": [], "total_reinicios": 0}


def _guardar_estado(estado: dict):
    STATE_FILE.write_text(json.dumps(estado, indent=2))


def _reinicios_ultima_hora(estado: dict) -> int:
    ahora = datetime.now(UTC)
    hace_1h = ahora - timedelta(hours=1)
    recientes = [r for r in estado.get("reinicios", []) if datetime.fromisoformat(r) > hace_1h]
    estado["reinicios"] = [
        r for r in estado.get("reinicios", []) if datetime.fromisoformat(r) > hace_1h
    ]
    return len(recientes)


# ── Checks de salud ───────────────────────────────────────────────────────────


def _leer_pid() -> int | None:
    try:
        return int(PID_FILE.read_text().strip())
    except Exception:
        return None


def _atlas_corriendo() -> bool:
    """Verifica si hay un proceso atlas_launcher.py corriendo (vía wmic)."""
    try:
        result = subprocess.run(
            ["wmic", "process", "where", "name='python.exe'", "get", "commandline"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return "atlas_launcher" in result.stdout.lower()
    except Exception:
        return False


def _pid_vivo(pid: int) -> bool:
    """Verifica si un PID está vivo. Usa OpenProcess (Windows API) porque
    os.kill(pid, 0) lanza SystemError en algunos entornos Windows/Python 3.12."""
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, SystemError):
            return False


def _leer_heartbeat() -> datetime | None:
    try:
        conn = sqlite3.connect(str(DB_FILE))
        row = conn.execute("SELECT ultimo_ciclo FROM atlas_heartbeat WHERE id=1").fetchone()
        conn.close()
        if row and row[0]:
            dt = datetime.fromisoformat(row[0])
            # El heartbeat se almacena en hora local (naive). Retornar sin tzinfo
            # para comparar con datetime.now() (también naive local).
            if dt.tzinfo is not None:
                dt = dt.replace(tzinfo=None)
            return dt
    except Exception:
        pass
    return None


def _leer_estado_ib() -> str | None:
    """Lee el campo `estado` del heartbeat — el motor reporta IB_OK / IB_DESCONECTADO."""
    try:
        conn = sqlite3.connect(str(DB_FILE))
        row = conn.execute("SELECT estado FROM atlas_heartbeat WHERE id=1").fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None


def _contar_warnings_instancias(ventana_s: int) -> int:
    """Cuenta líneas 'maximum number of running instances' en los últimos ventana_s segundos."""
    try:
        ahora = datetime.now()
        lineas = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        count = 0
        for linea in reversed(lineas[-500:]):  # revisar últimas 500 líneas
            # Solo contar run_cycle bloqueados; check_open_trades se bloquea normalmente durante trades
            if "maximum number of running instances" in linea and "run_cycle" in linea:
                # Extraer timestamp HH:MM:SS del inicio de línea
                try:
                    ts_str = linea[:8]
                    ts = datetime.strptime(
                        f"{ahora.strftime('%Y-%m-%d')} {ts_str}", "%Y-%m-%d %H:%M:%S"
                    )
                    edad = (ahora - ts).total_seconds()
                    # El log solo trae HH:MM:SS (sin fecha), así que reconstruimos
                    # con la fecha de HOY. Una línea de un día anterior cuyo reloj
                    # sea POSTERIOR a la hora actual da edad NEGATIVA: es un warning
                    # viejo (p.ej. de anteayer a las 20:07 leído a las 18:48), NO
                    # uno fresco. Solo contar dentro de [0, ventana]; nunca romper
                    # por edad, porque tras un reinicio el motor caído no logueó y
                    # las 500 líneas mezclan cronologías de varios días.
                    if 0 <= edad <= ventana_s:
                        count += 1
                except Exception:
                    continue
        return count
    except Exception:
        return 0


def check_health() -> tuple[bool, str]:
    """Retorna (saludable, motivo)."""
    pid = _leer_pid()

    # 1. PID muerto
    if pid and not _pid_vivo(pid):
        return False, f"PID {pid} no existe — ATLAS crashed"

    # 2. Sin heartbeat reciente
    hb = _leer_heartbeat()
    if hb is None:
        # Sin heartbeat puede significar arranque o BD vacía — no es error crítico solo
        pass
    else:
        age_s = (datetime.now() - hb).total_seconds()
        if age_s > MAX_HEARTBEAT_AGE_S:
            return False, (
                f"Heartbeat con {age_s:.0f}s de antigüedad "
                f"(> {MAX_HEARTBEAT_AGE_S}s) — motor congelado"
            )

    # 3. Scheduler bloqueado (max instances repetido)
    n_warnings = _contar_warnings_instancias(INSTANCES_WINDOW_S)
    if n_warnings >= INSTANCES_THRESHOLD:
        return False, (
            f"{n_warnings} warnings 'max instances' en {INSTANCES_WINDOW_S}s — scheduler bloqueado"
        )

    return True, "OK"


# ── Reinicio ──────────────────────────────────────────────────────────────────


def _matar_atlas():
    """Mata los procesos Python relacionados con ATLAS (atlas_launcher /
    atlas_runner), sin tocar el propio watchdog ni otros procesos python.

    Antes esto mataba TODOS los python.exe excepto os.getpid() — eso incluía
    el proceso padre del propio watchdog (la versión venv del intérprete
    que lanza atlas_watchdog.py), dejando al watchdog huérfano y sin
    posibilidad de re-arrancarse solo. Ahora se filtra por commandline.
    """
    pid = _leer_pid()
    killed = []

    if pid and pid != os.getpid() and _pid_vivo(pid):
        try:
            os.kill(pid, 9)  # SIGKILL en Windows equivale a TerminateProcess
            killed.append(pid)
        except Exception as exc:
            log.warning("No se pudo matar PID %d: %s", pid, exc)

    # También matar otros procesos de ATLAS que puedan estar colgados
    # (re-execs de atlas_launcher.py / atlas_runner.py), identificados por
    # su línea de comando — nunca por nombre genérico "python.exe".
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
            timeout=5,
        )
        for linea in result.stdout.splitlines():
            linea_low = linea.lower()
            if "atlas_launcher" not in linea_low and "atlas_runner" not in linea_low:
                continue
            partes = linea.strip().split(",")
            try:
                p = int(partes[-1])
            except (ValueError, IndexError):
                continue
            if p in killed or p == os.getpid():
                continue
            try:
                os.kill(p, 9)
                killed.append(p)
            except Exception:
                pass
    except Exception:
        pass

    if killed:
        log.info("Procesos terminados: %s", killed)


def _arrancar_atlas() -> int | None:
    """Arranca atlas_launcher.py como proceso independiente. Retorna PID o None."""
    try:
        env = os.environ.copy()
        env.update(
            {
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "TF_CPP_MIN_LOG_LEVEL": "3",
                "TF_ENABLE_ONEDNN_OPTS": "0",
                "PYTHONWARNINGS": "ignore",
            }
        )
        proc = subprocess.Popen(
            [str(VENV_PYTHON), str(LAUNCHER)],
            cwd=str(BASE),
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        log.info("ATLAS arrancado — PID %d", proc.pid)
        return proc.pid
    except Exception as exc:
        log.error("No se pudo arrancar ATLAS: %s", exc)
        return None


def _reiniciar(motivo: str, estado: dict, contar_para_limite: bool = True) -> bool:
    """Mata ATLAS y deja que start_atlas.bat lo reinicie via :loop.

    El watchdog NO arranca instancias nuevas para evitar instancias dobles:
      - start_atlas.bat tiene :loop que reinicia ATLAS en 10s tras un crash
      - Si el watchdog también arrancara, habría dos instancias compitiendo
        por el clientId=1 de IB Gateway → Error 326 en cascada

    El watchdog solo mata procesos congelados. El bat gestiona el arranque.

    `contar_para_limite`: si es False (arranque frío tras PC apagado) el reinicio
    NO se apunta en la lista de la última hora, para no disparar el circuit
    breaker de 5 reinicios/hora en un simple reencendido ruidoso.
    """
    log.warning("KILL: %s — start_atlas.bat reiniciara en ~10s", motivo)
    _escribir_status(f"KILL — {motivo} — esperando reinicio del bat")

    _matar_atlas()

    ahora_iso = datetime.now(UTC).isoformat()
    if contar_para_limite:
        estado.setdefault("reinicios", []).append(ahora_iso)
    estado["total_reinicios"] = estado.get("total_reinicios", 0) + 1
    estado["ultimo_reinicio"] = ahora_iso
    estado["ultimo_motivo"] = motivo
    _guardar_estado(estado)
    try:
        alertar_reinicio(motivo, intento=estado["total_reinicios"])
    except Exception as exc:
        log.warning("Telegram alertar_reinicio falló (watchdog sigue): %s", exc)
    log.info("Kill completado. El bat reiniciara ATLAS en ~10s.")
    return True


# ── Status visible ────────────────────────────────────────────────────────────


def _escribir_status(msg: str):
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        STATUS_FILE.write_text(f"[{ts}] {msg}\n", encoding="utf-8")
    except Exception:
        pass


# ── Loop principal ────────────────────────────────────────────────────────────


def main():
    from core.instance_guard import salir_si_ya_corriendo

    salir_si_ya_corriendo("atlas_watchdog.py")

    log.info("=" * 60)
    log.info("ATLAS Watchdog iniciado. PID=%d", os.getpid())
    log.info(
        "Chequeando cada %ds | HB max %ds | instancias threshold %d",
        CHECK_INTERVAL_S,
        MAX_HEARTBEAT_AGE_S,
        INSTANCES_THRESHOLD,
    )
    log.info("=" * 60)

    estado = _cargar_estado()
    # Gracia inicial desde el arranque del propio watchdog — evita una carrera
    # con un motor recién (re)lanzado: si el watchdog chequea antes de que el
    # motor nuevo escriba su PID/heartbeat frescos, ve el PID viejo (muerto) y
    # mata todo en cascada, incluyendo al motor recién arrancado.
    ultimo_reinicio_ts = datetime.now(UTC)
    ib_desconectado_desde: datetime | None = None
    ib_alerta_enviada = False

    while True:
        time.sleep(CHECK_INTERVAL_S)
        try:
            # Chequeo de IB independiente del estado del motor — no reinicia, solo avisa
            # (IBConnector tiene su propia lógica de reconexión automática)
            estado_ib = _leer_estado_ib()
            if estado_ib == "IB_DESCONECTADO":
                if ib_desconectado_desde is None:
                    ib_desconectado_desde = datetime.now(UTC)
                    ib_alerta_enviada = False
                elapsed_ib = (datetime.now(UTC) - ib_desconectado_desde).total_seconds()
                if elapsed_ib >= IB_DISCONNECT_ALERT_S and not ib_alerta_enviada:
                    log.warning("IB desconectado hace %.0fs — alertando", elapsed_ib)
                    try:
                        alertar_ib_desconectado(int(elapsed_ib // 60))
                    except Exception as exc:
                        log.warning("Telegram alertar_ib_desconectado falló: %s", exc)
                    ib_alerta_enviada = True
            else:
                ib_desconectado_desde = None
                ib_alerta_enviada = False

            # Período de gracia tras un reinicio
            if ultimo_reinicio_ts is not None:
                elapsed = (datetime.now(UTC) - ultimo_reinicio_ts).total_seconds()
                if elapsed < STARTUP_GRACE_S:
                    log.debug("Gracia post-reinicio: %.0fs / %ds", elapsed, STARTUP_GRACE_S)
                    _escribir_status(f"OK — gracia post-reinicio ({elapsed:.0f}s)")
                    continue

            saludable, motivo = check_health()

            if saludable:
                hb = _leer_heartbeat()
                age = ""
                if hb:
                    age_s = (datetime.now() - hb).total_seconds()
                    age = f" | HB hace {age_s:.0f}s"
                _escribir_status(f"OK{age} | reinicios_hora={_reinicios_ultima_hora(estado)}")
                log.debug("Salud OK%s", age)
                continue

            # ── ATLAS no está sano ────────────────────────────────────────────────
            log.warning("Salud FALLIDA: %s", motivo)

            # Arranque frío: si el heartbeat es de hace más de 1h, el motor no
            # estaba corriendo (PC apagado), no es un cuelgue real. Reiniciamos
            # igual, pero sin contarlo contra el circuit breaker de 5/hora — así
            # un reencendido nunca dispara el freno de 1h.
            hb_actual = _leer_heartbeat()
            es_arranque_frio = (
                hb_actual is not None
                and (datetime.now() - hb_actual).total_seconds() > COLD_START_AGE_S
            )
            if es_arranque_frio:
                log.info("Arranque frío detectado (heartbeat viejo) — reinicio no cuenta al límite")
                _reiniciar(motivo, estado, contar_para_limite=False)
                time.sleep(RESTART_WAIT_S)
                if not _atlas_corriendo():
                    log.warning(
                        "start_atlas.bat no reinició ATLAS en %ds — arrancando directamente",
                        RESTART_WAIT_S,
                    )
                    _arrancar_atlas()
                ultimo_reinicio_ts = datetime.now(UTC)
                continue

            # Verificar límite de reinicios por hora
            n_hora = _reinicios_ultima_hora(estado)
            if n_hora >= MAX_RESTARTS_PER_HOUR:
                alerta = (
                    f"ALERTA: {n_hora} reinicios en la última hora "
                    f"(límite {MAX_RESTARTS_PER_HOUR}). Esperando 1h antes de reintentar."
                )
                log.error(alerta)
                _escribir_status(alerta)
                time.sleep(3600)
                continue

            _reiniciar(motivo, estado)

            # Respaldo: si start_atlas.bat no reinicia ATLAS en RESTART_WAIT_S
            # (p.ej. su ventana cmd ya no existe), arrancarlo directamente para
            # evitar que el motor quede caído indefinidamente.
            time.sleep(RESTART_WAIT_S)
            if not _atlas_corriendo():
                log.warning(
                    "start_atlas.bat no reinició ATLAS en %ds — arrancando directamente",
                    RESTART_WAIT_S,
                )
                _arrancar_atlas()

            # Esperamos STARTUP_GRACE_S antes de volver a chequear para no
            # detectar el proceso recién (re)lanzado como un nuevo fallo.
            ultimo_reinicio_ts = datetime.now(UTC)

        except Exception as exc:
            log.error("Excepción inesperada en watchdog tick: %s", exc, exc_info=True)


if __name__ == "__main__":
    main()
