"""
Descarga velas 1m del NQ (contrato continuo) desde Databento GLBX.MDP3.
Requiere DATABENTO_API_KEY en .env

Uso:
    python tools/descargar_datos_databento.py
    python tools/descargar_datos_databento.py --start 2023-01-01 --end 2023-12-31
    python tools/descargar_datos_databento.py --preview   # estima costo sin descargar
"""
import sys
import argparse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

# ── Cargar .env ───────────────────────────────────────────────────────────────
def _leer_api_key() -> str:
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.exists():
        print("ERROR: archivo .env no encontrado.")
        print("Crea .env con: DATABENTO_API_KEY=tu_key_aqui")
        sys.exit(1)
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DATABENTO_API_KEY"):
            key = line.split("=", 1)[1].strip().strip('"').strip("'")
            if key and key != "tu_key_aqui":
                return key
    print("ERROR: DATABENTO_API_KEY no configurada en .env")
    print("Edita .env y reemplaza 'tu_key_aqui' con tu clave real.")
    sys.exit(1)


def _estimar_costo(client, start: str, end: str, symbol: str, dataset: str) -> None:
    """Consulta el costo estimado antes de descargar."""
    try:
        cost = client.metadata.get_cost(
            dataset=dataset,
            symbols=[symbol],
            stype_in="continuous",
            schema="ohlcv-1m",
            start=start,
            end=end,
        )
        print(f"  Costo estimado:  ${cost:.4f} USD en creditos")
    except Exception as exc:
        print(f"  No se pudo estimar costo: {exc}")


def descargar(start: str, end: str, preview: bool = False) -> None:
    import databento as db
    import pandas as pd

    DATASET = "GLBX.MDP3"
    SYMBOL  = "NQ.c.0"          # contrato continuo NQ
    SCHEMA  = "ohlcv-1m"
    OUT     = Path(__file__).parent.parent / "storage" / f"nq_databento_{start[:4]}.csv"

    api_key = _leer_api_key()
    client  = db.Historical(api_key)

    print("=" * 55)
    print("ATLAS — Descarga Databento")
    print("=" * 55)
    print(f"  Dataset:  {DATASET}")
    print(f"  Símbolo:  {SYMBOL}")
    print(f"  Schema:   {SCHEMA}")
    print(f"  Periodo:  {start} -> {end}")
    print()

    # Estimar costo siempre antes de descargar
    print("Estimando costo...")
    _estimar_costo(client, start, end, SYMBOL, DATASET)

    if preview:
        print("\nModo --preview: no se descargaron datos.")
        return

    # ── Saldo disponible ──────────────────────────────────────────────────────
    try:
        balance = client.metadata.get_dataset_range(DATASET)
        print(f"  Dataset disponible desde: {balance.start}")
    except Exception:
        pass

    # ── Descarga ──────────────────────────────────────────────────────────────
    print("\nDescargando...")
    try:
        data = client.timeseries.get_range(
            dataset=DATASET,
            symbols=[SYMBOL],
            stype_in="continuous",
            schema=SCHEMA,
            start=start,
            end=end,
        )
    except Exception as exc:
        print(f"ERROR al descargar: {exc}")
        sys.exit(1)

    # ── Convertir a DataFrame ─────────────────────────────────────────────────
    df = data.to_df()

    # Normalizar columnas al formato que usa ATLAS
    df = df.reset_index()
    rename = {
        "ts_event": "timestamp",
        "open":     "open",
        "high":     "high",
        "low":      "low",
        "close":    "close",
        "volume":   "volume",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    # Convertir precios de fixed-point (1e-9) si es necesario
    price_cols = ["open", "high", "low", "close"]
    for col in price_cols:
        if col in df.columns and df[col].max() > 1_000_000:
            df[col] = df[col] / 1e9

    # Seleccionar solo columnas necesarias
    cols = [c for c in ["timestamp", "open", "high", "low", "close", "volume"]
            if c in df.columns]
    df = df[cols]

    # ── Guardar CSV ───────────────────────────────────────────────────────────
    OUT.parent.mkdir(exist_ok=True)
    df.to_csv(OUT, index=False)

    print(f"\nResultado:")
    print(f"  Filas descargadas: {len(df):,}")
    print(f"  Periodo real:      {df['timestamp'].iloc[0]} -> {df['timestamp'].iloc[-1]}")
    print(f"  Guardado en:       {OUT}")
    print(f"\n  Primeras 3 filas:")
    print(df.head(3).to_string(index=False))
    print()
    print("Listo. Usa training/train_lstm.py --csv storage/nq_databento_2024.csv")
    print("para reentrenar el LSTM con estos datos.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Descarga datos NQ desde Databento")
    parser.add_argument("--start",   default="2024-01-01", help="Fecha inicio YYYY-MM-DD")
    parser.add_argument("--end",     default="2024-12-31", help="Fecha fin YYYY-MM-DD")
    parser.add_argument("--preview", action="store_true",  help="Solo estima costo, no descarga")
    args = parser.parse_args()

    descargar(args.start, args.end, preview=args.preview)
