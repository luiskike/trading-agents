#!/usr/bin/env python3
"""
Ensayo completo de arranque del sistema — ATLAS
Ejecuta la simulacion, verifica DB, archivos criticos y librerias.
No modifica datos de produccion.
"""
import os
import sys
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Habilitar ANSI en Windows
os.system("")

GREEN = "\033[92m"
RED   = "\033[91m"
CYAN  = "\033[96m"
BOLD  = "\033[1m"
DIM   = "\033[2m"
RESET = "\033[0m"

OK   = f"{GREEN}✅{RESET}"
FAIL = f"{RED}❌{RESET}"
SEP  = "═" * 51
SEP2 = "─" * 51

_results: dict = {}


# ─── Utilidades ─────────────────────────────────────────────

def _icon(cond: bool) -> str:
    return OK if cond else FAIL


def _hdr(n: int, titulo: str) -> None:
    print(f"\n{SEP2}")
    print(f"  {BOLD}{n}. {titulo}{RESET}")
    print(SEP2)


# ─── 1. Simulacion pre-mercado ───────────────────────────────

def run_simulacion() -> bool:
    _hdr(1, "Simulacion pre-mercado  (tests/simulacion_pre_mercado.py)")

    sim_path = ROOT / "tests" / "simulacion_pre_mercado.py"
    if not sim_path.exists():
        print(f"  {FAIL}  Archivo no encontrado: {sim_path}")
        _results["sim_ok"] = False
        return False

    proc = subprocess.run(
        [sys.executable, str(sim_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    # Imprimir la salida de la simulacion (con sangria)
    for line in proc.stdout.splitlines():
        print(f"  {line}")

    if proc.returncode != 0 and proc.stderr:
        stderr_lines = [l for l in proc.stderr.splitlines()
                        if not l.startswith(("WARNING:", "I0000", "w0000"))]
        if stderr_lines:
            print(f"\n  {DIM}[stderr relevante]{RESET}")
            for line in stderr_lines[:6]:
                print(f"  {DIM}{line}{RESET}")

    ok = proc.returncode == 0
    _results["sim_ok"] = ok
    print(f"\n  Resultado simulacion : {_icon(ok)}  "
          f"(exit code {proc.returncode})")
    return ok


# ─── 2. Estado de la base de datos ──────────────────────────

def check_db() -> bool:
    _hdr(2, "Base de datos  (storage/trading.db)")

    db_path = ROOT / "storage" / "trading.db"
    if not db_path.exists():
        print(f"  {FAIL}  Archivo no encontrado: {db_path}")
        _results["db_ok"] = False
        return False

    size_mb = db_path.stat().st_size / 1_048_576

    from data.db import connect, leer_heartbeat

    with connect() as conn:
        def _q(sql, *p):
            return conn.execute(sql, p).fetchone()

        cnt_1h, max_1h = _q("SELECT COUNT(*), MAX(timestamp) FROM market_data WHERE interval='1h'")
        cnt_1m, max_1m = _q("SELECT COUNT(*), MAX(timestamp) FROM market_data WHERE interval='1m'")
        cnt_1d, max_1d = _q("SELECT COUNT(*), MAX(timestamp) FROM market_data WHERE interval='1d'")
        cnt_trades,    = _q("SELECT COUNT(*) FROM trades")
        cnt_outputs,   = _q("SELECT COUNT(*) FROM agent_outputs")
        cnt_activity,  = _q("SELECT COUNT(*) FROM activity_log")

    max_1h = (max_1h or "—")[:19]
    max_1m = (max_1m or "—")[:19]
    max_1d = (max_1d or "—")[:10]

    hb = leer_heartbeat()
    hb_ok = hb is not None

    ok_1h = cnt_1h > 100
    ok_1m = cnt_1m > 0
    ok_all = ok_1h and hb_ok

    print(f"  Archivo          : {_icon(True)}  {db_path.name}  ({size_mb:.1f} MB)")
    print(f"  Velas 1h         : {_icon(ok_1h)}  {cnt_1h:>8,} filas  →  más reciente: {max_1h}")
    print(f"  Velas 1m         : {_icon(ok_1m)}  {cnt_1m:>8,} filas  →  más reciente: {max_1m}")
    print(f"  Velas 1d         : {_icon(cnt_1d > 0)}  {cnt_1d:>8,} filas  →  más reciente: {max_1d}")
    print(f"  Trades           : {_icon(True)}  {cnt_trades:>8,} registros")
    print(f"  Outputs agentes  : {_icon(True)}  {cnt_outputs:>8,} registros")
    print(f"  Activity log     : {_icon(True)}  {cnt_activity:>8,} registros")

    if hb:
        ciclos = hb.get("ciclos_completados", 0)
        precio = hb.get("ultimo_precio", 0)
        ultimo = hb.get("ultimo_ciclo")
        ts_str = ultimo.strftime("%Y-%m-%d %H:%M:%S") if ultimo else "—"

        # Calcular antigüedad del heartbeat
        if ultimo:
            edad_min = (datetime.now() - ultimo).total_seconds() / 60
            if edad_min < 5:
                estado_hb = f"{GREEN}ACTIVO{RESET}"
            elif edad_min < 60:
                estado_hb = f"{CYAN}RECIENTE{RESET}"
            else:
                estado_hb = "HISTÓRICO"
            edad_str = f"{edad_min:.0f} min atrás"
        else:
            estado_hb, edad_str = "—", "—"

        print(f"  Heartbeat        : {OK}  {estado_hb}  {ts_str}  ({edad_str})")
        print(f"  Último precio    :     {precio:>12,.2f}  |  ciclos={ciclos:,}")
    else:
        print(f"  Heartbeat        : {FAIL}  NO EXISTE  (motor nunca ha corrido)")

    _results["db_ok"]    = ok_all
    _results["hb_ok"]    = hb_ok
    _results["cnt_1h"]   = cnt_1h
    _results["cnt_1m"]   = cnt_1m
    _results["max_1h"]   = max_1h
    _results["max_1m"]   = max_1m
    return ok_all


# ─── 3. Archivos criticos ────────────────────────────────────

ARCHIVOS_CRITICOS = [
    ("models/lstm_nq.h5",      "Modelo LSTM (NQ Futures)"),
    ("storage/trading.db",     "Base de datos SQLite"),
    ("config.yaml",            "Configuracion principal"),
    ("core/atlas_runner.py",   "Motor ATLAS runner"),
    ("start_atlas.bat",        "Arranque motor (BAT)"),
    ("start_dashboard.bat",    "Arranque dashboard (BAT)"),
]


def check_archivos() -> bool:
    _hdr(3, "Archivos criticos")

    todos_ok = True
    for ruta_rel, descripcion in ARCHIVOS_CRITICOS:
        ruta = ROOT / ruta_rel
        existe = ruta.exists()
        if not existe:
            todos_ok = False
        size_str = ""
        if existe:
            size_b = ruta.stat().st_size
            if size_b >= 1_048_576:
                size_str = f"  ({size_b / 1_048_576:.1f} MB)"
            elif size_b >= 1_024:
                size_str = f"  ({size_b / 1_024:.0f} KB)"
            else:
                size_str = f"  ({size_b} B)"
        print(f"  {_icon(existe)}  {ruta_rel:<28}  {descripcion}{size_str}")

    _results["archivos_ok"] = todos_ok
    return todos_ok


# ─── 4. Librerias criticas ───────────────────────────────────

LIBRERIAS = [
    ("yfinance",          "yfinance",           "Datos de mercado"),
    ("pandas",            "pandas",             "DataFrames"),
    ("tensorflow",        "tensorflow",         "Red neuronal LSTM"),
    ("streamlit",         "streamlit",          "Dashboard web"),
    ("sklearn",           "sklearn",            "Metricas ML"),
    ("apscheduler",       "apscheduler",        "Scheduler del motor"),
    ("plyer",             "plyer",              "Notificaciones"),
]


def check_librerias() -> bool:
    _hdr(4, "Librerias criticas")

    # Suprimir logs de TF durante importacion
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
    os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

    todos_ok = True
    for nombre, modulo, descripcion in LIBRERIAS:
        try:
            mod = __import__(modulo)
            version = getattr(mod, "__version__", "?")
            print(f"  {OK}  {nombre:<16}  {descripcion:<28}  v{version}")
        except ImportError as exc:
            print(f"  {FAIL}  {nombre:<16}  {descripcion:<28}  ({exc})")
            todos_ok = False

    _results["libs_ok"] = todos_ok
    return todos_ok


# ─── 5. Resumen final ────────────────────────────────────────

def print_resumen() -> None:
    sim_ok   = _results.get("sim_ok",      False)
    db_ok    = _results.get("db_ok",       False)
    arch_ok  = _results.get("archivos_ok", False)
    libs_ok  = _results.get("libs_ok",     False)
    todo_ok  = sim_ok and db_ok and arch_ok and libs_ok

    resultado_str = (
        f"{GREEN}{BOLD}LISTO PARA MAÑANA{RESET}"
        if todo_ok else
        f"{RED}{BOLD}REVISAR{RESET}"
    )

    max_1h = _results.get("max_1h", "—")
    max_1m = _results.get("max_1m", "—")

    print(f"\n{SEP}")
    print(f"  {BOLD}ENSAYO PRE-MERCADO{RESET}")
    print(SEP)
    print(f"  {'Simulacion:':<18} {_icon(sim_ok)}")
    print(f"  {'Base de datos:':<18} {_icon(db_ok)}  "
          f"1h→{max_1h}  1m→{max_1m}")
    print(f"  {'Archivos:':<18} {_icon(arch_ok)}")
    print(f"  {'Librerias:':<18} {_icon(libs_ok)}")
    print(f"  {'Resultado:':<18} {resultado_str}")
    print(SEP)

    if not todo_ok:
        print(f"\n  {RED}Puntos pendientes:{RESET}")
        if not sim_ok:
            print(f"    • Simulacion de señal no paso — revisar tests/simulacion_pre_mercado.py")
        if not db_ok:
            if not _results.get("hb_ok"):
                print(f"    • Heartbeat ausente — ¿ha corrido el motor alguna vez?")
            if _results.get("cnt_1h", 0) <= 100:
                print(f"    • Pocas velas 1h ({_results.get('cnt_1h', 0)}) — ejecutar descarga de datos")
        if not arch_ok:
            print(f"    • Faltan archivos criticos — ver seccion 3")
        if not libs_ok:
            print(f"    • Faltan librerias — ejecutar: pip install -r requirements.txt")
        print()


# ─── Main ────────────────────────────────────────────────────

def main() -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n{SEP}")
    print(f"  {BOLD}ENSAYO PRE-MERCADO — ATLAS{RESET}")
    print(f"  {now}")
    print(SEP)

    run_simulacion()
    check_db()
    check_archivos()
    check_librerias()
    print_resumen()

    todo_ok = all([
        _results.get("sim_ok"),
        _results.get("db_ok"),
        _results.get("archivos_ok"),
        _results.get("libs_ok"),
    ])
    sys.exit(0 if todo_ok else 1)


if __name__ == "__main__":
    main()
