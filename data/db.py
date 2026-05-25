import sqlite3
import json
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).parent.parent / "storage" / "trading.db"


def connect():
    return sqlite3.connect(DB_PATH)


def crear_tablas():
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
    print(f"Tablas OK en: {DB_PATH}")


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


if __name__ == "__main__":
    crear_tablas()
    print(f"DB existe: {DB_PATH.exists()}")
