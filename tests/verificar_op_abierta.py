import sqlite3

conn = sqlite3.connect('storage/trading.db')
cur = conn.cursor()

cur.execute("""
    SELECT id, direccion, precio_entrada, stop, take,
           estrategia_principal, fecha_apertura
    FROM trades WHERE fecha_cierre IS NULL
    ORDER BY id DESC LIMIT 1
""")
row = cur.fetchone()

if not row:
    print("No hay operaciones abiertas")
else:
    cur.execute("""
        SELECT close, timestamp FROM market_data
        ORDER BY timestamp DESC LIMIT 1
    """)
    precio_row = cur.fetchone()
    if not precio_row:
        print("Sin precio disponible en market_data")
    else:
        precio, ts = precio_row
        trade_id, direccion, entrada, stop, take, estrategia, apertura = row

        pnl = (precio - entrada) * 2 if direccion == 'BUY' else (entrada - precio) * 2

        print(f"Operacion #{trade_id} — {direccion} | {estrategia}")
        print(f"Apertura:  {str(apertura)[:16]}")
        print(f"Entrada:   {entrada}")
        print(f"Stop:      {stop}")
        print(f"Take:      {take}")
        print(f"Precio:    {precio}  ({str(ts)[:16]})")
        print(f"PnL:       ${pnl:.2f}")
        print()

        if direccion == 'BUY':
            if precio <= stop:
                print(">>> STOP LOSS SE ACTIVARIA <<<")
            elif precio >= take:
                print(">>> TAKE PROFIT SE ACTIVARIA <<<")
            else:
                print(f"En curso — faltan {take - precio:.2f} pts al take")
                print(f"En curso — faltan {precio - stop:.2f} pts al stop")
        elif direccion == 'SELL':
            if precio >= stop:
                print(">>> STOP LOSS SE ACTIVARIA <<<")
            elif precio <= take:
                print(">>> TAKE PROFIT SE ACTIVARIA <<<")
            else:
                print(f"En curso — faltan {precio - take:.2f} pts al take")
                print(f"En curso — faltan {stop - precio:.2f} pts al stop")

conn.close()
