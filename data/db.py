import sqlite3
import json
import logging
from pathlib import Path
from datetime import datetime, timedelta

DB_PATH = Path(__file__).parent.parent / "storage" / "trading.db"
_tablas_creadas = False  # evita llamadas redundantes dentro del mismo proceso

logger = logging.getLogger(__name__)

# Un cierre cuyo |slippage| supera este umbral NO refleja el bracket previsto:
# normalmente es un windfall/desastre por un hueco de monitoreo (el motor no
# evaluó el take/stop a tiempo y el precio se fugó del nivel). Su PnL realizado
# es real para la cuenta, pero NO es alpha de la estrategia y contamina la
# expectativa. Ver trade #76 (2026-06-12, +809pts sobre take por finde sin
# monitoreo). PNL_NORMALIZADO_SQL devuelve el PnL "al nivel teórico del bracket"
# (descontando ese slippage anómalo) para usarlo en métricas de rendimiento.
SLIPPAGE_ANOMALO_PTS = 150.0
VALOR_PUNTO_MNQ = 2.0   # $/punto/contrato

# slippage_pts = pts adversos entre nivel teórico y precio real (positivo=peor).
# pnl_normalizado = pnl + slippage_pts * valor_punto  → lleva el resultado al
# nivel del bracket tanto si el slippage fue a favor (windfall) como en contra.
PNL_NORMALIZADO_SQL = (
    "CASE WHEN slippage_pts IS NOT NULL "
    f"AND ABS(slippage_pts) > {SLIPPAGE_ANOMALO_PTS} "
    f"THEN pnl + slippage_pts * {VALOR_PUNTO_MNQ} * COALESCE(tamano, 1) "
    "ELSE pnl END"
)


def es_slippage_anomalo(slippage_pts) -> bool:
    return slippage_pts is not None and abs(float(slippage_pts)) > SLIPPAGE_ANOMALO_PTS


def pnl_normalizado(pnl, slippage_pts, tamano=1) -> float:
    """PnL al nivel teórico del bracket, descontando slippage de ejecución
    anómalo (windfall/desastre por hueco de monitoreo). Para métricas de
    expectativa/PF; NO para equity realizado de la cuenta."""
    pnl = float(pnl or 0)
    if es_slippage_anomalo(slippage_pts):
        return pnl + float(slippage_pts) * VALOR_PUNTO_MNQ * float(tamano or 1)
    return pnl


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    # WAL: lectores y escritores no se bloquean entre sí — mitiga
    # "database is locked" con los 8+ agentes escribiendo concurrentemente.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def crear_tablas():
    global _tablas_creadas
    if _tablas_creadas:
        return
    with connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS market_data (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT    UNIQUE,
                open      REAL,
                high      REAL,
                low       REAL,
                close     REAL,
                volume    REAL,
                interval  TEXT    DEFAULT '1d'
            );
            CREATE TABLE IF NOT EXISTS agent_outputs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp   TEXT,
                agent_name  TEXT,
                output_json TEXT,
                confidence  REAL
            );
            CREATE TABLE IF NOT EXISTS trades (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha_apertura TEXT,
                fecha_cierre   TEXT,
                direccion      TEXT,
                precio_entrada REAL,
                precio_salida  REAL,
                tamano         REAL,
                stop           REAL,
                take           REAL,
                motivo_cierre  TEXT,
                pnl            REAL,
                snapshot_id    INTEGER
            );
            CREATE TABLE IF NOT EXISTS agent_snapshots (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp    TEXT,
                outputs_json TEXT
            );
            CREATE TABLE IF NOT EXISTS feedback (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id   INTEGER,
                agent_name TEXT,
                texto      TEXT,
                valoracion REAL,
                timestamp  TEXT
            );
            CREATE TABLE IF NOT EXISTS conversations (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp  TEXT,
                role       TEXT,
                agent_name TEXT,
                mensaje    TEXT
            );
            CREATE TABLE IF NOT EXISTS model_versions (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name          TEXT,
                ruta_archivo        TEXT,
                fecha_entrenamiento TEXT,
                metricas_json       TEXT,
                activo              INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS activity_log (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                tipo      TEXT,
                agente    TEXT,
                mensaje   TEXT,
                datos_json TEXT
            );
            CREATE TABLE IF NOT EXISTS autonomous_stats (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha        TEXT UNIQUE,
                total_ops    INTEGER DEFAULT 0,
                wins         INTEGER DEFAULT 0,
                losses       INTEGER DEFAULT 0,
                pnl_dia      REAL    DEFAULT 0.0,
                mejor_op     REAL    DEFAULT 0.0,
                peor_op      REAL    DEFAULT 0.0,
                racha_actual INTEGER DEFAULT 0,
                racha_tipo   TEXT    DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS model_performance (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp        TEXT,
                agent_name       TEXT,
                accuracy_antes   REAL,
                accuracy_despues REAL,
                ops_usadas       INTEGER,
                mejoro           INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS macro_events (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha      TEXT,
                hora_et    TEXT,
                nombre     TEXT,
                impacto    TEXT,
                procesado  INTEGER DEFAULT 0,
                UNIQUE(fecha, hora_et, nombre)
            );
            CREATE TABLE IF NOT EXISTS daily_lessons (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha                 TEXT UNIQUE,
                regimen_dominante     TEXT,
                estrategia_activa     TEXT,
                mejor_op_id           INTEGER,
                peor_op_id            INTEGER,
                patron_detectado      TEXT,
                tarea_manana          TEXT,
                contenido_completo_json TEXT,
                generado_en           TEXT
            );
            CREATE TABLE IF NOT EXISTS trader_profile (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha_analisis        TEXT,
                total_ops             INTEGER DEFAULT 0,
                win_rate              REAL    DEFAULT 0.0,
                fortalezas_json       TEXT,
                mejoras_json          TEXT,
                estrategia_recomendada TEXT,
                horario_recomendado   TEXT
            );
            CREATE TABLE IF NOT EXISTS market_sentiment (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp    TEXT,
                fuente       TEXT,
                score        REAL,
                n_titulares  INTEGER,
                detalle_json TEXT
            );
            CREATE TABLE IF NOT EXISTS senales_contrafactuales (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp     TEXT,
                candidato     TEXT,
                senal_final   TEXT,
                bloqueado_por TEXT,
                confianza     REAL,
                umbral        REAL,
                precio        REAL,
                contexto_json TEXT,
                precio_15m    REAL,
                precio_30m    REAL,
                precio_60m    REAL,
                etiquetado    INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS atlas_heartbeat (
                id                 INTEGER PRIMARY KEY,
                ultimo_ciclo       TEXT,
                ultimo_precio      REAL,
                ultima_vela        TEXT,
                ciclos_completados INTEGER DEFAULT 0,
                estado             TEXT    DEFAULT 'OK'
            );
        """)
    # Migración: agregar columna interval si la DB ya existía sin ella
    with connect() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(market_data)").fetchall()]
        if "interval" not in cols:
            conn.execute("ALTER TABLE market_data ADD COLUMN interval TEXT DEFAULT '1d'")
    # Migración: agregar simulado y notas a trades
    with connect() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()]
        if "simulado" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN simulado INTEGER DEFAULT 0")
        if "notas" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN notas TEXT")
        if "autonoma" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN autonoma INTEGER DEFAULT 0")
        if "estrategia_principal" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN estrategia_principal TEXT")
        if "contexto_mercado" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN contexto_mercado TEXT")
        if "razon_entrada" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN razon_entrada TEXT")
        if "razon_salida" not in cols:
            conn.execute("ALTER TABLE trades ADD COLUMN razon_salida TEXT")
        if "slippage_pts" not in cols:
            # pts adversos entre el nivel teórico (stop/take) y el precio real
            # de salida — separa "pérdida por decisión" de "pérdida por ejecución"
            conn.execute("ALTER TABLE trades ADD COLUMN slippage_pts REAL")
        if "post_precio_15m" not in cols:
            # post-mortem: precio 15/30/60 min DESPUÉS del cierre + veredicto
            # ("recuperaba"/"seguia_mal" en losses, "seguia_bien"/"reversion"
            # en wins) — etiqueta si el cierre fue correcto o prematuro
            conn.execute("ALTER TABLE trades ADD COLUMN post_precio_15m REAL")
            conn.execute("ALTER TABLE trades ADD COLUMN post_precio_30m REAL")
            conn.execute("ALTER TABLE trades ADD COLUMN post_precio_60m REAL")
            conn.execute("ALTER TABLE trades ADD COLUMN post_veredicto TEXT")
            conn.execute("ALTER TABLE trades ADD COLUMN post_etiquetado INTEGER DEFAULT 0")
    _tablas_creadas = True
    logger.debug("Tablas OK en: %s", DB_PATH)


def insertar_vela(df_row, interval="1d"):
    ts = str(df_row.name)
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO market_data (timestamp, open, high, low, close, volume, interval) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts, float(df_row["Open"]), float(df_row["High"]),
             float(df_row["Low"]), float(df_row["Close"]), float(df_row["Volume"]), interval)
        )


def obtener_ultimas_velas(n, interval=None):
    with connect() as conn:
        if interval:
            rows = conn.execute(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM market_data WHERE interval=? ORDER BY timestamp DESC LIMIT ?",
                (interval, n)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM market_data ORDER BY timestamp DESC LIMIT ?", (n,)
            ).fetchall()
    return rows


def insertar_output_agente(agent_name, output_json, confidence):
    ts = datetime.utcnow().isoformat()
    payload = output_json if isinstance(output_json, str) else json.dumps(output_json)
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_outputs (timestamp, agent_name, output_json, confidence) "
            "VALUES (?, ?, ?, ?)",
            (ts, agent_name, payload, confidence)
        )


def obtener_ultimos_outputs(n=10):
    with connect() as conn:
        return conn.execute(
            "SELECT timestamp, agent_name, output_json, confidence "
            "FROM agent_outputs ORDER BY timestamp DESC LIMIT ?", (n,)
        ).fetchall()


def log_actividad(tipo: str, agente: str, mensaje: str, datos=None):
    ts = datetime.utcnow().isoformat()
    payload = json.dumps(datos) if datos is not None else None
    with connect() as conn:
        conn.execute(
            "INSERT INTO activity_log (timestamp, tipo, agente, mensaje, datos_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (ts, tipo, agente, mensaje, payload)
        )


def obtener_ultima_actividad():
    with connect() as conn:
        return conn.execute(
            "SELECT timestamp, tipo, agente, mensaje FROM activity_log "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()


def obtener_trades_autonomos_abiertos():
    with connect() as conn:
        return conn.execute(
            "SELECT id, direccion, precio_entrada, stop, take, estrategia_principal, "
            "fecha_apertura, contexto_mercado, tamano "
            "FROM trades WHERE autonoma=1 AND fecha_cierre IS NULL"
        ).fetchall()


def insertar_senal_contrafactual(candidato: str, senal_final: str,
                                 bloqueado_por: str | None, confianza: float,
                                 umbral: float, precio: float, contexto: dict):
    """Registra una señal candidata (operada o no) para etiquetarla después
    con el precio 15/30/60 min — ~400 muestras/día para el meta-modelo vs
    ~10 trades/día reales."""
    ts = datetime.utcnow().isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT INTO senales_contrafactuales "
            "(timestamp, candidato, senal_final, bloqueado_por, confianza, "
            " umbral, precio, contexto_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, candidato, senal_final, bloqueado_por, confianza, umbral,
             precio, json.dumps(contexto, ensure_ascii=False))
        )


def _serie_close_1m():
    """Serie pandas de closes 1m (índice datetime UTC) o None si no hay velas."""
    import pandas as pd
    with connect() as conn:
        velas = conn.execute(
            "SELECT timestamp, close FROM market_data WHERE interval='1m' "
            "ORDER BY timestamp DESC LIMIT 1500"
        ).fetchall()
    if not velas:
        return None
    idx = pd.to_datetime([v[0] for v in velas], utc=True)
    return pd.Series([float(v[1]) for v in velas], index=idx).sort_index()


def _precio_en(serie, objetivo, ahora):
    """Close de la primera vela 1m >= objetivo, o None si aún no existe."""
    import pandas as pd
    if ahora < objetivo + pd.Timedelta(minutes=1):
        return None
    pos = serie.index.searchsorted(objetivo)
    if pos >= len(serie):
        return None
    return float(serie.iloc[pos])


def etiquetar_contrafactuales() -> int:
    """Rellena precio_15m/30m/60m de las señales contrafactuales pendientes
    usando las velas 1m de market_data. Devuelve filas actualizadas."""
    import pandas as pd
    with connect() as conn:
        pend = conn.execute(
            "SELECT id, timestamp, precio_15m, precio_30m, precio_60m "
            "FROM senales_contrafactuales WHERE etiquetado=0"
        ).fetchall()
    if not pend:
        return 0
    serie = _serie_close_1m()
    if serie is None:
        return 0
    ahora = pd.Timestamp.now(tz="UTC")
    actualizadas = 0
    with connect() as conn:
        for sid, ts, p15, p30, p60 in pend:
            t0 = pd.to_datetime(ts, utc=True)
            vals = {}
            for col, mins, actual in (("precio_15m", 15, p15),
                                      ("precio_30m", 30, p30),
                                      ("precio_60m", 60, p60)):
                if actual is None:
                    p = _precio_en(serie, t0 + pd.Timedelta(minutes=mins), ahora)
                    if p is not None:
                        vals[col] = p
            if vals:
                completo = all(
                    vals.get(c, v) is not None
                    for c, v in (("precio_15m", p15), ("precio_30m", p30),
                                 ("precio_60m", p60))
                )
                sets = ", ".join(f"{c}=?" for c in vals)
                if completo:
                    sets += ", etiquetado=1"
                conn.execute(
                    f"UPDATE senales_contrafactuales SET {sets} WHERE id=?",
                    list(vals.values()) + [sid]
                )
                actualizadas += 1
        # Higiene: señales >24h sin completar (huecos de datos nocturnos/finde)
        # se cierran con lo que tengan para no acumular pendientes sin fin.
        limite = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        conn.execute(
            "UPDATE senales_contrafactuales SET etiquetado=1 "
            "WHERE etiquetado=0 AND timestamp < ?", (limite,)
        )
    return actualizadas


def etiquetar_postmortem() -> int:
    """Post-mortem de trades cerrados: rellena el precio 15/30/60 min después
    del cierre y un veredicto sobre si el cierre fue correcto o prematuro.
    Veredictos:
      - losses: 'recuperaba' (el precio volvió a cruzar la entrada → cierre
        prematuro) o 'seguia_mal' (cierre correcto, no se recuperó).
      - wins:   'seguia_bien' (el precio siguió a favor → salida temprana) o
        'reversion' (salida correcta, el precio se dio la vuelta).
    Devuelve trades actualizados."""
    import pandas as pd
    with connect() as conn:
        pend = conn.execute(
            "SELECT id, fecha_cierre, direccion, precio_entrada, precio_salida, "
            "pnl, post_precio_15m, post_precio_30m, post_precio_60m "
            "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "AND pnl IS NOT NULL AND post_etiquetado=0"
        ).fetchall()
    if not pend:
        return 0
    serie = _serie_close_1m()
    if serie is None:
        return 0
    ahora = pd.Timestamp.now(tz="UTC")
    actualizados = 0
    with connect() as conn:
        for (tid, fc, direccion, entrada, salida, pnl,
             p15, p30, p60) in pend:
            t0 = pd.to_datetime(fc, utc=True)
            vals = {}
            for col, mins, actual in (("post_precio_15m", 15, p15),
                                      ("post_precio_30m", 30, p30),
                                      ("post_precio_60m", 60, p60)):
                if actual is None:
                    p = _precio_en(serie, t0 + pd.Timedelta(minutes=mins), ahora)
                    if p is not None:
                        vals[col] = p
            if not vals:
                continue
            f15 = vals.get("post_precio_15m", p15)
            f30 = vals.get("post_precio_30m", p30)
            f60 = vals.get("post_precio_60m", p60)
            completo = all(v is not None for v in (f15, f30, f60))
            sets = ", ".join(f"{c}=?" for c in vals)
            args = list(vals.values())
            if completo:
                entrada = float(entrada)
                salida = float(salida)
                if float(pnl) < 0:
                    if direccion == "BUY":
                        recupero = any(p >= entrada for p in (f15, f30, f60))
                    else:
                        recupero = any(p <= entrada for p in (f15, f30, f60))
                    veredicto = "recuperaba" if recupero else "seguia_mal"
                else:
                    if direccion == "BUY":
                        seguia = f60 > salida
                    else:
                        seguia = f60 < salida
                    veredicto = "seguia_bien" if seguia else "reversion"
                sets += ", post_veredicto=?, post_etiquetado=1"
                args.append(veredicto)
            conn.execute(f"UPDATE trades SET {sets} WHERE id=?", args + [tid])
            actualizados += 1
        # Higiene: cierres >24h sin velas disponibles quedan marcados
        limite = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        conn.execute(
            "UPDATE trades SET post_etiquetado=1 "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "AND post_etiquetado=0 AND fecha_cierre < ?", (limite,)
        )
    return actualizados


def racha_perdidas_consecutivas() -> tuple[int, str | None]:
    """Trades autónomos consecutivos con pnl<0, contados desde el cierre más
    reciente hacia atrás. Devuelve (racha, fecha_cierre del loss más reciente).
    Leído de DB para que el circuit breaker cubra TODOS los caminos de cierre
    (incluido check_stops_basico/Guardia) y sobreviva reinicios del watchdog."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl, fecha_cierre FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT 10"
        ).fetchall()
    racha = 0
    ultima_fecha = None
    for pnl, fecha_cierre in rows:
        if float(pnl) < 0:
            racha += 1
            if ultima_fecha is None:
                ultima_fecha = fecha_cierre
        else:
            break
    return racha, ultima_fecha


def actualizar_stop_trade(trade_id: int, nuevo_stop: float):
    with connect() as conn:
        conn.execute(
            "UPDATE trades SET stop=? WHERE id=?",
            (nuevo_stop, trade_id)
        )


def cerrar_trade_autonomo(trade_id: int, precio_salida: float, pnl: float,
                          motivo: str, razon_salida: str,
                          slippage_pts: float | None = None):
    ts = datetime.utcnow().isoformat()
    with connect() as conn:
        conn.execute(
            "UPDATE trades SET fecha_cierre=?, precio_salida=?, pnl=?, "
            "motivo_cierre=?, razon_salida=?, slippage_pts=? WHERE id=?",
            (ts, precio_salida, pnl, motivo, razon_salida, slippage_pts, trade_id)
        )


def contar_trades_autonomos_hoy() -> int:
    today = datetime.utcnow().strftime("%Y-%m-%d")
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE autonoma=1 AND fecha_apertura LIKE ?",
            (today + "%",)
        ).fetchone()
    return int(row[0])


def drawdown_autonomo_hoy(precio_actual: float | None = None) -> float:
    """PnL realizado autónomo del día + PnL flotante de ops abiertas."""
    today = datetime.utcnow().strftime("%Y-%m-%d")
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(pnl), 0.0) FROM trades "
            "WHERE autonoma=1 AND fecha_cierre LIKE ? AND pnl IS NOT NULL",
            (today + "%",)
        ).fetchone()
        pnl_cerrado = float(row[0])

        pnl_flotante = 0.0
        if precio_actual is not None:
            ops = conn.execute(
                "SELECT precio_entrada, direccion, tamano FROM trades "
                "WHERE fecha_cierre IS NULL AND autonoma=1"
            ).fetchall()
            for entrada, direccion, tamano in ops:
                e = float(entrada or 0)
                valor_punto = 2.0 * float(tamano or 1)   # MNQ ~$2/punto/contrato
                pnl_flotante += (
                    (precio_actual - e) * valor_punto if direccion == "BUY"
                    else (e - precio_actual) * valor_punto
                )

    return pnl_cerrado + pnl_flotante


def guardar_sentiment(fuente: str, score: float, n_titulares: int, detalle: list):
    ts = datetime.utcnow().isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT INTO market_sentiment (timestamp, fuente, score, n_titulares, detalle_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (ts, fuente, score, n_titulares, json.dumps(detalle, ensure_ascii=False))
        )


def guardar_daily_lesson(fecha: str, regimen: str, estrategia: str,
                          mejor_op_id, peor_op_id, patron: str,
                          tarea: str, contenido: dict):
    ts = datetime.utcnow().isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO daily_lessons "
            "(fecha, regimen_dominante, estrategia_activa, mejor_op_id, peor_op_id, "
            " patron_detectado, tarea_manana, contenido_completo_json, generado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fecha, regimen, estrategia, mejor_op_id, peor_op_id,
             patron, tarea, json.dumps(contenido, ensure_ascii=False), ts)
        )


def obtener_lesson_hoy() -> dict | None:
    hoy = datetime.utcnow().strftime("%Y-%m-%d")
    with connect() as conn:
        row = conn.execute(
            "SELECT fecha, regimen_dominante, estrategia_activa, patron_detectado, "
            "tarea_manana, contenido_completo_json, generado_en "
            "FROM daily_lessons WHERE fecha=?", (hoy,)
        ).fetchone()
    if not row:
        return None
    return {
        "fecha": row[0], "regimen": row[1], "estrategia": row[2],
        "patron": row[3], "tarea": row[4],
        "contenido": json.loads(row[5]) if row[5] else {},
        "generado_en": row[6],
    }


def obtener_lesson_reciente() -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT fecha, regimen_dominante, estrategia_activa, patron_detectado, "
            "tarea_manana, contenido_completo_json, generado_en "
            "FROM daily_lessons ORDER BY fecha DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    return {
        "fecha": row[0], "regimen": row[1], "estrategia": row[2],
        "patron": row[3], "tarea": row[4],
        "contenido": json.loads(row[5]) if row[5] else {},
        "generado_en": row[6],
    }


def guardar_trader_profile(total_ops: int, win_rate: float,
                            fortalezas: list, mejoras: list,
                            estrategia_rec: str, horario_rec: str):
    ts = datetime.utcnow().isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT INTO trader_profile "
            "(fecha_analisis, total_ops, win_rate, fortalezas_json, mejoras_json, "
            " estrategia_recomendada, horario_recomendado) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts, total_ops, win_rate,
             json.dumps(fortalezas, ensure_ascii=False),
             json.dumps(mejoras, ensure_ascii=False),
             estrategia_rec, horario_rec)
        )


def obtener_trader_profile() -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT fecha_analisis, total_ops, win_rate, fortalezas_json, "
            "mejoras_json, estrategia_recomendada, horario_recomendado "
            "FROM trader_profile ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    return {
        "fecha": row[0], "total_ops": row[1], "win_rate": row[2],
        "fortalezas": json.loads(row[3]) if row[3] else [],
        "mejoras":    json.loads(row[4]) if row[4] else [],
        "estrategia_rec": row[5],
        "horario_rec": row[6],
    }


def actualizar_heartbeat(precio: float, timestamp_vela: str, estado: str = "OK"):
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    with connect() as conn:
        existing = conn.execute(
            "SELECT ciclos_completados FROM atlas_heartbeat WHERE id=1"
        ).fetchone()
        if existing:
            ciclos = (existing[0] or 0) + 1
            conn.execute(
                "UPDATE atlas_heartbeat SET ultimo_ciclo=?, ultimo_precio=?, "
                "ultima_vela=?, ciclos_completados=?, estado=? WHERE id=1",
                (ts, precio, timestamp_vela, ciclos, estado)
            )
        else:
            conn.execute(
                "INSERT INTO atlas_heartbeat (id, ultimo_ciclo, ultimo_precio, "
                "ultima_vela, ciclos_completados, estado) VALUES (1, ?, ?, ?, 1, ?)",
                (ts, precio, timestamp_vela, estado)
            )


def leer_heartbeat() -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT ultimo_ciclo, ultimo_precio, ultima_vela, ciclos_completados, estado "
            "FROM atlas_heartbeat WHERE id=1"
        ).fetchone()
    if not row:
        return None
    try:
        ultimo = datetime.strptime(row[0], '%Y-%m-%d %H:%M:%S')
    except Exception:
        return None
    return {
        "ultimo_ciclo":       ultimo,
        "ultimo_precio":      row[1],
        "ultima_vela":        row[2],
        "ciclos_completados": row[3],
        "estado":             row[4],
    }


if __name__ == "__main__":
    crear_tablas()
    print(f"DB existe: {DB_PATH.exists()}")
