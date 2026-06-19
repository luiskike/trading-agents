"""Test de conexión a IB Gateway — paper trading puerto 4002."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from ib_insync import IB, Future, util

HOST = "127.0.0.1"
PUERTO = 4002
CLIENT_ID = 1

util.startLoop()  # necesario fuera de Jupyter


def test_conexion():
    ib = IB()

    # ── 1. Conectar ───────────────────────────────────────────────────────────
    print(f"\nConectando a IB Gateway {HOST}:{PUERTO}...")
    try:
        ib.connect(HOST, PUERTO, clientId=CLIENT_ID, timeout=10, readonly=True)
    except Exception as exc:
        print(f"  ERROR: no se pudo conectar — {exc}")
        print("\n  Verifica que IB Gateway esté abierto y configurado:")
        print("  • Puerto: 4002 (paper)")
        print("  • API → Enable ActiveX and Socket Clients: activado")
        print("  • Trusted IPs: 127.0.0.1")
        return

    print(f"  Conectado: {ib.isConnected()}")

    # ── 2. Info de la cuenta ──────────────────────────────────────────────────
    print("\nCuenta paper:")
    cuenta = ""
    try:
        managed = ib.managedAccounts()
        cuenta = managed[0] if managed else ""
        print(f"  Número de cuenta: {cuenta}")

        nlv = next(
            (
                v.value
                for v in ib.accountValues(cuenta)
                if v.tag == "NetLiquidation" and v.currency == "USD"
            ),
            None,
        )
        cash = next(
            (
                v.value
                for v in ib.accountValues(cuenta)
                if v.tag == "CashBalance" and v.currency == "USD"
            ),
            None,
        )
        print(f"  Net Liquidation Value: ${float(nlv):,.2f}" if nlv else "  NLV: sin datos")
        print(f"  Cash disponible:       ${float(cash):,.2f}" if cash else "  Cash: sin datos")
    except Exception as exc:
        print(f"  Error obteniendo cuenta: {exc}")

    # ── 3. Precio del MNQ ─────────────────────────────────────────────────────
    print("\nPrecio MNQ (Micro NQ Futures):")
    try:
        # Pedir todos los detalles y elegir el front month (vencimiento más próximo)
        mnq_gen = Future("MNQ", exchange="CME", currency="USD")
        detalles = ib.reqContractDetails(mnq_gen)
        if not detalles:
            print("  ERROR: sin detalles de contrato MNQ")
        else:
            # Ordenar por fecha de vencimiento y tomar el primero (front month)
            detalles.sort(key=lambda d: d.contract.lastTradeDateOrContractMonth)
            mnq = detalles[0].contract
            print(f"  Contrato: {mnq.localSymbol}  vencimiento: {mnq.lastTradeDateOrContractMonth}")

            import math

            # Tipo 3 = datos diferidos (15-20 min) — disponibles sin suscripción
            ib.reqMarketDataType(3)
            ticker = ib.reqMktData(mnq, "", False, False)
            ib.sleep(3)

            def _val(x):
                return x if x is not None and not math.isnan(x) and x > 0 else None

            precio = _val(ticker.last) or _val(ticker.close) or _val(ticker.bid)
            bid = _val(ticker.bid)
            ask = _val(ticker.ask)

            if precio:
                print(f"  Último precio:  {precio:,.2f}  (datos diferidos ~15min)")
                if bid:
                    print(f"  Bid:            {bid:,.2f}")
                if ask:
                    print(f"  Ask:            {ask:,.2f}")
                if bid and ask:
                    print(f"  Spread:         {ask - bid:.2f} pts")
            else:
                # Fallback: barra histórica más reciente
                print("  Sin tick en tiempo real — consultando última barra histórica...")
                barras = ib.reqHistoricalData(
                    mnq,
                    endDateTime="",
                    durationStr="1 D",
                    barSizeSetting="5 mins",
                    whatToShow="TRADES",
                    useRTH=False,
                    formatDate=1,
                )
                if barras:
                    ultima = barras[-1]
                    print(f"  Último cierre histórico: {ultima.close:,.2f}  ({ultima.date})")
                else:
                    print("  Sin datos disponibles (mercado cerrado y sin historial)")

            ib.cancelMktData(mnq)
    except Exception as exc:
        print(f"  Error obteniendo precio MNQ: {exc}")

    # ── 4. Posiciones abiertas ────────────────────────────────────────────────
    print("\nPosiciones abiertas:")
    try:
        posiciones = ib.positions(cuenta)
        if posiciones:
            for p in posiciones:
                print(f"  {p.contract.localSymbol}: {p.position} contratos @ avg {p.avgCost:,.2f}")
        else:
            print("  Sin posiciones abiertas")
    except Exception as exc:
        print(f"  Error: {exc}")

    # ── 5. Desconectar ────────────────────────────────────────────────────────
    ib.disconnect()
    print("\nDesconectado. Test completado.\n")


if __name__ == "__main__":
    test_conexion()
