import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import yfinance as yf
import pandas as pd
from datetime import datetime, timedelta

from data.db import connect, crear_tablas, insertar_vela, obtener_ultimas_velas


def _flatten_columns(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


def descargar_historico(ticker="NQ=F", years=5):
    crear_tablas()
    start = (datetime.now() - timedelta(days=years * 365)).strftime("%Y-%m-%d")
    df = yf.download(ticker, start=start, interval="1d", progress=False)
    if df.empty:
        print("No se descargaron datos.")
        return 0

    df = _flatten_columns(df)

    with connect() as conn:
        antes = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]
        for ts, row in df.iterrows():
            conn.execute(
                "INSERT OR IGNORE INTO market_data (timestamp, open, high, low, close, volume) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(ts), float(row["Open"]), float(row["High"]),
                 float(row["Low"]), float(row["Close"]), float(row["Volume"]))
            )
        despues = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]

    insertados = despues - antes
    print(f"Histórico {ticker}: {insertados} velas nuevas de {len(df)} descargadas (total en DB: {despues})")
    return insertados


def descargar_vela_reciente(ticker="NQ=F", interval="1m"):
    crear_tablas()
    df = yf.download(ticker, period="1d", interval=interval, progress=False)
    if df.empty:
        print("Sin datos recientes.")
        return None

    df = _flatten_columns(df)
    row = df.iloc[-1].copy()
    row.name = df.index[-1]
    ts = str(row.name)

    with connect() as conn:
        existe = conn.execute(
            "SELECT 1 FROM market_data WHERE timestamp=?", (ts,)
        ).fetchone()

    if not existe:
        insertar_vela(row)
        print(f"Vela insertada: {ts} | Close: {float(row['Close']):.2f}")
    else:
        print(f"Vela ya existe: {ts} | Close: {float(row['Close']):.2f}")

    return row


def cargar_dataframe(n_velas=200):
    crear_tablas()
    rows = obtener_ultimas_velas(n_velas)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.sort_values("timestamp").set_index("timestamp")
    return df


if __name__ == "__main__":
    descargar_historico("NQ=F", years=5)
    df = cargar_dataframe(200)
    print(f"\nDataFrame listo para agentes: {len(df)} filas")
    print(df.tail(3))
