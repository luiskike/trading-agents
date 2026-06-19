"""IBConnector — interfaz con Interactive Brokers via ib_insync."""

import asyncio
import logging
import math
import os
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from ib_insync import IB, Future, MarketOrder

logger = logging.getLogger("ATLAS")


def _ensure_event_loop() -> None:
    """ib_insync requiere un event loop en el thread llamante.
    En threads no-principales Python 3.10+ no hay loop por defecto."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("loop closed")
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


class IBConnector:
    """Conector a IB Gateway / TWS para paper o live trading."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        puerto: int = 4002,
        client_id: int | None = None,
        cuenta: str = "",
    ):
        self._ib = IB()
        self._host = host
        self._puerto = puerto
        # clientId dinámico basado en PID: cada proceso obtiene un ID único (1-999)
        self._client_id = client_id if client_id is not None else (os.getpid() % 999 + 1)
        self._cuenta = cuenta
        self._contratos: dict[str, object] = {}  # caché symbol → contrato calificado
        self._precio_cache: float | None = None  # actualizado por el hilo dedicado
        self._hilo_precio: threading.Thread | None = None

    # ── Conexión ──────────────────────────────────────────────────────────────

    def conectar(self, reintentos: int = 2, espera_retry: int = 18) -> bool:
        """Conecta a IB Gateway y arranca el hilo de precio persistente.
        Si clientId está en uso (Error 326), reintenta hasta `reintentos` veces
        esperando `espera_retry` segundos — IB tarda ~15s en liberar la conexión."""
        import time

        _ensure_event_loop()
        for intento in range(1, reintentos + 2):  # +2: intento base + reintentos
            try:
                self._ib.connect(
                    self._host,
                    self._puerto,
                    clientId=self._client_id,
                    timeout=10,
                    readonly=False,
                )
                self._ib.reqMarketDataType(3)  # datos diferidos sin suscripción de mercado
                cuentas = self._ib.managedAccounts()
                if not self._cuenta and cuentas:
                    self._cuenta = cuentas[0]
                logger.info(
                    "IBConnector: conectado %s:%s cuenta=%s", self._host, self._puerto, self._cuenta
                )

                # Hilo daemon: suscripción persistente — nunca cancela, precio siempre fresco
                self._hilo_precio = threading.Thread(
                    target=self._hilo_precio_loop,
                    args=("MNQ",),
                    daemon=True,
                    name="IB-precio",
                )
                self._hilo_precio.start()
                return True

            except Exception as exc:
                msg = str(exc)
                # Error 326 = clientId en uso — IB Gateway aún no liberó la conexión anterior
                if "326" in msg or "clientId" in msg.lower() or "already in use" in msg.lower():
                    if intento <= reintentos:
                        logger.warning(
                            "IBConnector: clientId %d en uso, reintentando en %ds "
                            "(intento %d/%d)...",
                            self._client_id,
                            espera_retry,
                            intento,
                            reintentos,
                        )
                        self._ib = IB()  # nuevo objeto limpio para el retry
                        time.sleep(espera_retry)
                        continue
                logger.error("IBConnector.conectar: %s", exc)
                return False
        return False  # todos los reintentos agotados

    def desconectar(self):
        if self._ib.isConnected():
            self._ib.disconnect()
            logger.info("IBConnector: desconectado")

    @property
    def conectado(self) -> bool:
        return self._ib.isConnected()

    # ── Contrato ──────────────────────────────────────────────────────────────

    def _front_month(self, symbol: str):
        """Devuelve el contrato de futuros vigente más próximo (excluye expirados)."""
        if symbol in self._contratos:
            return self._contratos[symbol]
        gen = Future(symbol, exchange="CME", currency="USD")
        detalles = self._ib.reqContractDetails(gen)
        if not detalles:
            raise ValueError(f"Sin detalles de contrato para {symbol}")
        detalles.sort(key=lambda d: d.contract.lastTradeDateOrContractMonth)
        # IB sigue listando el contrato vencido el día después de su last-trade
        # (p.ej. MNQM6 lastTrade=20260618 el 2026-06-19), y tomar detalles[0] a
        # ciegas elegía ese expirado → feed congelado / órdenes en contrato muerto.
        # Roll: quedarnos con el vencimiento más próximo cuyo last-trade sea hoy o
        # posterior. Si por algún motivo no hay vigentes, caer al más próximo.
        hoy = datetime.now(UTC).strftime("%Y%m%d")
        vigentes = [d for d in detalles if d.contract.lastTradeDateOrContractMonth >= hoy]
        contrato = (vigentes or detalles)[0].contract
        if vigentes and detalles[0] is not vigentes[0]:
            logger.info(
                "IBConnector: %s rollover — descartado %s (lastTrade=%s) por vencido, usando %s",
                symbol,
                detalles[0].contract.localSymbol,
                detalles[0].contract.lastTradeDateOrContractMonth,
                contrato.localSymbol,
            )
        self._contratos[symbol] = contrato
        logger.debug(
            "IBConnector: front month %s = %s (%s)",
            symbol,
            contrato.localSymbol,
            contrato.lastTradeDateOrContractMonth,
        )
        return contrato

    # ── Precio ────────────────────────────────────────────────────────────────

    def obtener_precio(self, symbol: str = "MNQ") -> float | None:
        """Retorna el precio en caché (actualizado cada ~2s por el hilo dedicado).
        Retorna None si el hilo aún no recibió el primer tick → yfinance_loader usa yfinance."""
        return self._precio_cache

    def _hilo_precio_loop(self, symbol: str) -> None:
        """Hilo daemon con suscripción persistente a market data.
        Se suscribe UNA vez al arrancar y actualiza _precio_cache cada 2s sin cancelar."""
        _ensure_event_loop()
        try:
            contrato = self._front_month(symbol)
            ticker = self._ib.reqMktData(contrato, "", False, False)
            logger.info("IBConnector: suscripcion persistente MktData iniciada (%s)", symbol)

            def _v(x):
                return x if x is not None and not math.isnan(x) and x > 0 else None

            while self._ib.isConnected():
                self._ib.sleep(2)
                precio = _v(ticker.last) or _v(ticker.close) or _v(ticker.bid)
                if precio:
                    es_primer = self._precio_cache is None
                    self._precio_cache = float(precio)
                    if es_primer:
                        logger.info("IB precio inicial: %.2f", self._precio_cache)

        except Exception as exc:
            logger.warning("IBConnector._hilo_precio_loop: %s — hilo terminado", exc)

    # ── Órdenes ───────────────────────────────────────────────────────────────

    def colocar_orden(self, direccion: str, cantidad: int = 1, symbol: str = "MNQ") -> int | None:
        """Coloca una orden de mercado BUY o SELL. Retorna orderId o None."""
        _ensure_event_loop()
        try:
            contrato = self._front_month(symbol)
            orden = MarketOrder(
                action=direccion.upper(),
                totalQuantity=cantidad,
                account=self._cuenta,
                tif="GTC",
            )
            trade = self._ib.placeOrder(contrato, orden)
            self._ib.sleep(1)
            logger.info(
                "IBConnector: orden %s %d %s orderId=%s estado=%s",
                direccion,
                cantidad,
                symbol,
                trade.order.orderId,
                trade.orderStatus.status,
            )
            return trade.order.orderId
        except Exception as exc:
            logger.error("IBConnector.colocar_orden: %s", exc)
            return None

    def verificar_fill(self, order_id: int) -> dict | None:
        """Retorna el fill de una orden ejecutada, o None si no hay fill aún."""
        try:
            for fill in self._ib.fills():
                if fill.execution.orderId == order_id:
                    return {
                        "order_id": order_id,
                        "precio_fill": float(fill.execution.price),
                        "cantidad": int(fill.execution.shares),
                        "tiempo": str(fill.execution.time),
                        "comision": float(fill.commissionReport.commission),
                    }
        except Exception as exc:
            logger.warning("IBConnector.verificar_fill: %s", exc)
        return None

    def cancelar_orden(self, order_id: int):
        """Cancela una orden pendiente por su orderId."""
        try:
            for o in self._ib.orders():
                if o.orderId == order_id:
                    self._ib.cancelOrder(o)
                    logger.info("IBConnector: orden %d cancelada", order_id)
                    return
        except Exception as exc:
            logger.warning("IBConnector.cancelar_orden: %s", exc)

    # ── Posiciones y PnL ──────────────────────────────────────────────────────

    def obtener_posiciones(self) -> list[dict]:
        """Lista de posiciones abiertas en la cuenta."""
        try:
            return [
                {
                    "simbolo": pos.contract.localSymbol,
                    "cantidad": int(pos.position),
                    "costo_avg": float(pos.avgCost),
                    "cuenta": pos.account,
                }
                for pos in self._ib.positions(self._cuenta)
            ]
        except Exception as exc:
            logger.warning("IBConnector.obtener_posiciones: %s", exc)
        return []

    def obtener_pnl(self) -> dict:
        """PnL realizado y no realizado de la cuenta."""
        try:
            pnl_list = self._ib.pnl(self._cuenta)
            if pnl_list:
                p = pnl_list[0]
                real = float(p.realizedPnL or 0.0)
                no_real = float(p.unrealizedPnL or 0.0)
                return {
                    "realizado": real,
                    "no_realizado": no_real,
                    "total": real + no_real,
                }
        except Exception as exc:
            logger.warning("IBConnector.obtener_pnl: %s", exc)
        return {"realizado": 0.0, "no_realizado": 0.0, "total": 0.0}

    def saldo_cuenta(self) -> float:
        """Net Liquidation Value de la cuenta."""
        try:
            for v in self._ib.accountValues(self._cuenta):
                if v.tag == "NetLiquidation" and v.currency == "USD":
                    return float(v.value)
        except Exception as exc:
            logger.warning("IBConnector.saldo_cuenta: %s", exc)
        return 0.0
