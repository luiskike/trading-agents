import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from data.db import connect
from data.yfinance_loader import descargar_vela_reciente

TICKER = "NQ=F"
INTERVALO_SEG = 60


def contar_velas():
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM market_data").fetchone()[0]


if __name__ == "__main__":
    print(f"Scheduler iniciado — actualizando cada {INTERVALO_SEG}s. Ctrl+C para detener.\n")
    try:
        while True:
            row = descargar_vela_reciente(TICKER)
            total = contar_velas()
            if row is not None:
                ts_str = datetime.now().strftime("%H:%M:%S")
                print(
                    f"[{ts_str}] Close: {float(row['Close']):>10.2f} | Total velas en DB: {total}"
                )
            time.sleep(INTERVALO_SEG)
    except KeyboardInterrupt:
        print("\nScheduler detenido por el usuario.")
