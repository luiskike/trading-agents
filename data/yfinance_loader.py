import logging
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

from data.db import connect, crear_tablas, insertar_vela, obtener_ultimas_velas

logger = logging.getLogger("ATLAS")

# ── Singleton IBConnector opcional ───────────────────────────────────────────
# background_engine llama a set_ib_connector() al arrancar si broker.tipo=ib_*
# El resto del código llama a precio_actual_nq() sin importarle la fuente.

_ib_connector = None

# Semáforo: máximo 3 descargas yfinance simultáneas.
# Threads daemon colgados (símbolo inválido, red caída) se acumulan sin este límite
# y pueden agotar recursos hasta bloquear el scheduler por horas.
_dl_sem = threading.Semaphore(3)


def set_ib_connector(conector) -> None:
    """Registra el IBConnector activo. Llamar desde background_engine al init."""
    global _ib_connector
    _ib_connector = conector
    logger.info("yfinance_loader: IBConnector registrado como fuente primaria de precio")


def precio_actual_nq(symbol: str = "MNQ") -> float | None:
    """
    Retorna el precio actual del NQ/MNQ.
    Fuente primaria: IBConnector si está conectado.
    Fallback: yfinance (NQ=F, última vela 1m).
    Retorna None si ambas fuentes fallan.
    """
    # Intentar IB primero
    if _ib_connector is not None and _ib_connector.conectado:
        try:
            precio = _ib_connector.obtener_precio(symbol)
            if precio:
                logger.debug("precio_actual_nq: IB → %.2f", precio)
                return precio
        except Exception as exc:
            logger.warning("precio_actual_nq: IB falló (%s) — usando yfinance", exc)

    # Fallback yfinance
    try:
        df = yf_download_seguro("NQ=F", timeout=7, period="1d", interval="1m", progress=False)
        if df is not None and not df.empty:
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                df.columns = df.columns.get_level_values(0)
            precio = float(df["Close"].dropna().iloc[-1])
            logger.debug("precio_actual_nq: yfinance → %.2f", precio)
            return precio
    except Exception as exc:
        logger.warning("precio_actual_nq: yfinance falló: %s", exc)

    return None


def yf_download_seguro(ticker: str, timeout: int = 7, **kwargs):
    """Envuelve yf.download con límite de tiempo via threading y un retry.

    Intenta la descarga hasta 2 veces (espera 2s entre intentos).
    Si ambos intentos superan `timeout` segundos devuelve None.
    Evita que un cuelgue de red bloquee el scheduler durante horas.
    El semáforo _dl_sem limita a 3 descargas concurrentes máximo.
    """
    if not _dl_sem.acquire(blocking=False):
        logger.warning("yf_download_seguro: semáforo lleno (>3 activos) — omitiendo %s", ticker)
        return None

    try:

        def _intento() -> tuple:
            result = [None]
            exc_holder = [None]

            def _target():
                try:
                    result[0] = yf.download(ticker, **kwargs)
                except Exception as e:
                    exc_holder[0] = e

            t = threading.Thread(target=_target, daemon=True)
            t.start()
            t.join(timeout=timeout)
            return result[0], exc_holder[0], t.is_alive()

        for intento in range(1, 3):
            data, exc, colgado = _intento()

            if colgado:
                logger.warning(
                    "yf_download_seguro: timeout %ds (intento %d/2) para %s interval=%s",
                    timeout,
                    intento,
                    ticker,
                    kwargs.get("interval", "?"),
                )
                if intento < 2:
                    threading.Event().wait(2)  # pausa 2s antes del retry
                continue

            if exc:
                raise exc

            return data

        logger.warning(
            "yf_download_seguro: ambos intentos fallaron para %s — devolviendo None", ticker
        )
        return None

    finally:
        _dl_sem.release()


def _flatten_columns(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


# ── Histórico diario ─────────────────────────────────────────────────────────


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
                "INSERT OR IGNORE INTO market_data "
                "(timestamp, open, high, low, close, volume, interval) "
                "VALUES (?, ?, ?, ?, ?, ?, '1d')",
                (
                    str(ts),
                    float(row["Open"]),
                    float(row["High"]),
                    float(row["Low"]),
                    float(row["Close"]),
                    float(row["Volume"]),
                ),
            )
        despues = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]

    insertados = despues - antes
    print(f"Historico {ticker} 1d: {insertados} velas nuevas de {len(df)} (total DB: {despues})")
    return insertados


# ── Histórico intradía (1h) en bloques de 60 días ───────────────────────────


def descargar_historico_intradiario(ticker="NQ=F", interval="1h", years=2):
    """
    Descarga hasta 730 días de datos intradía en bloques de 60 días
    para respetar los límites de la API de yfinance.
    Inserta en market_data evitando duplicados por timestamp.
    """
    crear_tablas()

    dias_max = 729  # yfinance admite máx ~730 días para 1h
    dias_total = min(years * 365, dias_max)
    bloque = 60

    end = datetime.now()
    start = end - timedelta(days=dias_total)

    total_insertados = 0
    t = start
    bloque_num = 0

    print(
        f"Descargando {ticker} intervalo={interval} ({dias_total} dias en bloques de {bloque})..."
    )

    while t < end:
        t_end = min(t + timedelta(days=bloque), end)
        bloque_num += 1

        df = yf.download(
            ticker,
            start=t.strftime("%Y-%m-%d"),
            end=t_end.strftime("%Y-%m-%d"),
            interval=interval,
            progress=False,
        )

        if not df.empty:
            df = _flatten_columns(df)
            with connect() as conn:
                antes = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]
                for ts, row in df.iterrows():
                    conn.execute(
                        "INSERT OR IGNORE INTO market_data "
                        "(timestamp, open, high, low, close, volume, interval) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            str(ts),
                            float(row["Open"]),
                            float(row["High"]),
                            float(row["Low"]),
                            float(row["Close"]),
                            float(row["Volume"]),
                            interval,
                        ),
                    )
                despues = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]
            nuevas = despues - antes
            total_insertados += nuevas
            print(
                f"  Bloque {bloque_num:2d} | {t.strftime('%Y-%m-%d')} a "
                f"{t_end.strftime('%Y-%m-%d')} | {nuevas:4d} velas nuevas"
            )
        else:
            print(
                f"  Bloque {bloque_num:2d} | {t.strftime('%Y-%m-%d')} a "
                f"{t_end.strftime('%Y-%m-%d')} | sin datos"
            )

        t = t_end

    with connect() as conn:
        total_interval = conn.execute(
            "SELECT COUNT(*) FROM market_data WHERE interval=?", (interval,)
        ).fetchone()[0]
        total_db = conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]

    print(f"\nVelas {interval} en DB : {total_interval}")
    print(f"Total velas en DB    : {total_db}")
    print(f"Nuevas insertadas    : {total_insertados}")
    return total_insertados


# ── Vela más reciente ────────────────────────────────────────────────────────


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
        existe = conn.execute("SELECT 1 FROM market_data WHERE timestamp=?", (ts,)).fetchone()

    if not existe:
        insertar_vela(row, interval=interval)
        print(f"Vela insertada: {ts} | Close: {float(row['Close']):.2f}")
    else:
        print(f"Vela ya existe: {ts} | Close: {float(row['Close']):.2f}")

    return row


# ── Cargar DataFrame desde SQLite ────────────────────────────────────────────


def cargar_dataframe(n_velas=200, interval=None):
    """
    Carga las últimas n_velas de market_data.
    Si se especifica interval (ej: '1h', '1d'), filtra por ese intervalo.
    """
    rows = obtener_ultimas_velas(n_velas, interval=interval)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.sort_values("timestamp").set_index("timestamp")
    return df


if __name__ == "__main__":
    descargar_historico("NQ=F", years=5)
    df = cargar_dataframe(200, interval="1d")
    print(f"\nDataFrame diario: {len(df)} filas")
    print(df.tail(3))
