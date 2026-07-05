"""IBConnector — interfaz con Interactive Brokers via ib_insync.

ib_insync (igual que ib_async) NO es seguro de usar desde varios hilos: el objeto IB
se liga al event loop del hilo que lo construye/conecta, y llamarlo desde otro hilo con
un loop distinto CUELGA (p.ej. reqContractDetails no retorna nunca). Esto rompía el
feed de precio: el hilo daemon de precio creaba su propio loop y se colgaba, así que
precio_cache jamás se poblaba y ATLAS caía a yfinance.

Solución: un único hilo dedicado ("IB-loop") es dueño del event loop y de la conexión.
TODA llamada IB se serializa sobre ese loop con asyncio.run_coroutine_threadsafe. Los
hilos externos (scheduler, etc.) solo envían trabajo a ese loop y esperan el resultado.
El precio se actualiza con una task de polling que corre dentro del loop.
"""

import asyncio
import logging
import math
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from ib_insync import IB, Future, MarketOrder

logger = logging.getLogger("ATLAS")

_TIMEOUT = 15  # s máx. para una llamada IB marshalada al loop
# Un precio en caché más viejo que esto se considera STALE → obtener_precio devuelve None
# y el consumidor cae a yfinance. Evita servir un feed IB congelado como si fuera vivo
# (p.ej. si la task de polling murió o la conexión quedó muda tras un tropiezo).
_PRECIO_MAX_EDAD_S = 30.0


def _precio_valido(x) -> float | None:
    """Devuelve x como float si es un precio usable (no None, no NaN, > 0); si no, None."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or v <= 0:
        return None
    return v


class IBConnector:
    """Conector a IB Gateway / TWS para paper o live trading (thread-safe)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        puerto: int = 4002,
        client_id: int | None = None,
        cuenta: str = "",
    ):
        self._host = host
        self._puerto = puerto
        # clientId dinámico basado en PID: cada proceso obtiene un ID único (1-999)
        self._client_id = client_id if client_id is not None else (os.getpid() % 999 + 1)
        self._cuenta = cuenta
        self._contratos: dict[str, object] = {}  # caché symbol → contrato calificado
        self._precio_cache: float | None = None  # poblado por la task de polling en el loop
        self._precio_ts: float = 0.0  # time.monotonic() del último tick válido (para staleness)
        self._ib: IB | None = None  # creado DENTRO del hilo IB (se liga a su loop)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ib_thread: threading.Thread | None = None
        self._loop_listo = threading.Event()

    # ── Hilo dueño del event loop ───────────────────────────────────────────────

    def _run_ib_loop(self) -> None:
        """Corre en el hilo IB-loop: crea el loop y el objeto IB (que se liga a este
        loop) y procesa eventos para siempre."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ib = IB()
        self._loop_listo.set()
        loop.run_forever()

    def _submit(self, coro, timeout: float = _TIMEOUT):
        """Ejecuta una corrutina en el loop del hilo IB y espera el resultado.
        Seguro de llamar desde cualquier hilo EXCEPTO el propio hilo IB."""
        if self._loop is None:
            raise RuntimeError("IBConnector: loop no iniciado")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    @staticmethod
    def _siguiente_client_id(cid: int) -> int:
        """Rota el clientId dentro de 1..999. Un reconexión inmediata reutilizando el
        MISMO clientId que la conexión recién cerrada falla con timeout/Error 326 porque
        IB Gateway todavía no lo ha liberado; rotar a otro id evita ese choque."""
        return (cid % 999) + 1

    # ── Conexión ──────────────────────────────────────────────────────────────

    def conectar(self, reintentos: int = 2, espera_retry: int = 18) -> bool:
        """Arranca el hilo IB-loop, conecta a IB Gateway y deja corriendo la
        suscripción de precio. Si clientId está en uso (Error 326), reintenta."""
        import time

        if self._ib_thread is None or not self._ib_thread.is_alive():
            self._ib_thread = threading.Thread(
                target=self._run_ib_loop, daemon=True, name="IB-loop"
            )
            self._ib_thread.start()
            if not self._loop_listo.wait(timeout=5):
                logger.error("IBConnector: el hilo IB-loop no arrancó")
                return False

        for intento in range(1, reintentos + 2):  # +2: intento base + reintentos
            try:
                self._submit(
                    self._ib.connectAsync(
                        self._host,
                        self._puerto,
                        clientId=self._client_id,
                        timeout=10,
                        readonly=False,
                    ),
                    timeout=20,
                )
                self._submit(self._post_connect("MNQ"))
                logger.info(
                    "IBConnector: conectado %s:%s cuenta=%s", self._host, self._puerto, self._cuenta
                )
                return True
            except Exception as exc:
                msg = str(exc)
                # Error 326 = clientId en uso; TimeoutError = IB aún no liberó la conexión
                # anterior (su str viene vacío, así que se detecta por TIPO, no por texto).
                es_id_ocupado = (
                    "326" in msg or "clientid" in msg.lower() or "already in use" in msg.lower()
                )
                es_timeout = isinstance(exc, TimeoutError)  # cubre asyncio/concurrent (3.11+)
                if intento <= reintentos and (es_id_ocupado or es_timeout):
                    nuevo_id = self._siguiente_client_id(self._client_id)
                    logger.warning(
                        "IBConnector: conexión falló (%s) con clientId %d — reintento %d/%d "
                        "con clientId %d en %ds...",
                        "id ocupado" if es_id_ocupado else "timeout",
                        self._client_id,
                        intento,
                        reintentos,
                        nuevo_id,
                        espera_retry,
                    )
                    self._client_id = nuevo_id  # rota: evita reusar el id no liberado
                    try:
                        self._submit(self._reset_ib())  # IB limpio para el retry
                    except Exception:
                        pass
                    time.sleep(espera_retry)
                    continue
                logger.error("IBConnector.conectar: %s", exc)
                return False
        return False  # reintentos agotados

    async def _reset_ib(self) -> None:
        self._ib = IB()

    async def _post_connect(self, symbol: str) -> None:
        """En el loop IB: tipo de datos diferidos, cuenta y suscripción persistente
        de precio (con task de polling que actualiza precio_cache)."""
        self._ib.reqMarketDataType(3)  # datos diferidos sin suscripción de mercado
        cuentas = self._ib.managedAccounts()
        if not self._cuenta and cuentas:
            self._cuenta = cuentas[0]
        contrato = await self._front_month_async(symbol)
        logger.info("IBConnector: suscripcion persistente MktData iniciada (%s)", symbol)
        self._loop.create_task(self._price_poll(contrato))

    async def _price_poll(self, contrato) -> None:
        """Task dentro del loop: suscribe reqMktData y lee el ticker cada 2s,
        actualizando precio_cache.

        Auto-sanable: si la lectura del ticker cae con una excepción mientras la
        conexión IB sigue viva, re-suscribe y continúa en vez de morir en silencio
        (lo que congelaba el precio hasta el siguiente reinicio). Solo termina cuando
        la conexión IB se cae de verdad; entonces el detector de FREEZE de
        BackgroundEngine se encarga de reconectar."""
        _v = _precio_valido
        while self._ib.isConnected():
            try:
                ticker = self._ib.reqMktData(contrato, "", False, False)
                while self._ib.isConnected():
                    await asyncio.sleep(2)
                    precio = _v(ticker.last) or _v(ticker.close) or _v(ticker.bid)
                    if precio:
                        es_primer = self._precio_cache is None
                        self._precio_cache = float(precio)
                        self._precio_ts = time.monotonic()
                        if es_primer:
                            logger.info("IB precio inicial: %.2f", self._precio_cache)
            except Exception as exc:
                logger.warning("IBConnector._price_poll: %s — re-suscribiendo (conexión viva)", exc)
                await asyncio.sleep(2)  # evita bucle caliente si reqMktData falla repetido
        logger.info("IBConnector._price_poll: conexión IB caída — polling detenido")

    def desconectar(self):
        try:
            if self._ib is not None and self._ib.isConnected():
                self._submit(self._disconnect_coro(), timeout=10)
        except Exception as exc:
            logger.warning("IBConnector.desconectar: %s", exc)
        finally:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._loop.stop)
            logger.info("IBConnector: desconectado")

    async def _disconnect_coro(self) -> None:
        self._ib.disconnect()

    @property
    def conectado(self) -> bool:
        # isConnected() solo lee un flag de estado — seguro fuera del loop.
        return self._ib is not None and self._ib.isConnected()

    # ── Contrato ──────────────────────────────────────────────────────────────

    async def _front_month_async(self, symbol: str):
        """Resuelve (y cachea) el contrato de futuros vigente más próximo.
        Debe correr en el loop IB (usa la variante Async de reqContractDetails)."""
        if symbol in self._contratos:
            return self._contratos[symbol]
        gen = Future(symbol, exchange="CME", currency="USD")
        detalles = await self._ib.reqContractDetailsAsync(gen)
        if not detalles:
            raise ValueError(f"Sin detalles de contrato para {symbol}")
        contrato = self._seleccionar_front_month(detalles, symbol)
        self._contratos[symbol] = contrato
        return contrato

    @staticmethod
    def _seleccionar_front_month(detalles, symbol: str):
        """Elige el vencimiento vigente más próximo, descartando los expirados.
        IB sigue listando el contrato vencido el día después de su last-trade
        (p.ej. MNQM6 lastTrade=20260618 el 2026-06-19); tomar el primero a ciegas
        elegía ese muerto → feed congelado / órdenes en contrato vencido."""
        detalles = sorted(detalles, key=lambda d: d.contract.lastTradeDateOrContractMonth)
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
        return contrato

    # ── Precio ────────────────────────────────────────────────────────────────

    def obtener_precio(self, symbol: str = "MNQ") -> float | None:
        """Retorna el precio en caché (actualizado cada ~2s por la task del loop), o None si
        aún no llegó el primer tick o si el último es STALE (>_PRECIO_MAX_EDAD_S). En ambos
        casos yfinance_loader cae a yfinance — nunca se opera sobre un feed IB congelado."""
        if self._precio_cache is None:
            return None
        if time.monotonic() - self._precio_ts > _PRECIO_MAX_EDAD_S:
            return None  # feed mudo (polling muerto/conexión muda): mejor yfinance fresco
        return self._precio_cache

    # ── Órdenes ───────────────────────────────────────────────────────────────

    def colocar_orden(self, direccion: str, cantidad: int = 1, symbol: str = "MNQ") -> int | None:
        """Coloca una orden de mercado BUY o SELL. Retorna orderId o None."""
        try:
            return self._submit(self._colocar_orden_coro(direccion, cantidad, symbol))
        except Exception as exc:
            logger.error("IBConnector.colocar_orden: %s", exc)
            return None

    async def _colocar_orden_coro(self, direccion: str, cantidad: int, symbol: str) -> int:
        contrato = await self._front_month_async(symbol)
        orden = MarketOrder(
            action=direccion.upper(),
            totalQuantity=cantidad,
            account=self._cuenta,
            tif="GTC",
        )
        trade = self._ib.placeOrder(contrato, orden)
        await asyncio.sleep(1)
        logger.info(
            "IBConnector: orden %s %d %s orderId=%s estado=%s",
            direccion,
            cantidad,
            symbol,
            trade.order.orderId,
            trade.orderStatus.status,
        )
        return trade.order.orderId

    def verificar_fill(self, order_id: int) -> dict | None:
        """Retorna el fill de una orden ejecutada, o None si no hay fill aún."""
        try:
            return self._submit(self._verificar_fill_coro(order_id))
        except Exception as exc:
            logger.warning("IBConnector.verificar_fill: %s", exc)
            return None

    async def _verificar_fill_coro(self, order_id: int) -> dict | None:
        for fill in self._ib.fills():
            if fill.execution.orderId == order_id:
                return {
                    "order_id": order_id,
                    "precio_fill": float(fill.execution.price),
                    "cantidad": int(fill.execution.shares),
                    "tiempo": str(fill.execution.time),
                    "comision": float(fill.commissionReport.commission),
                }
        return None

    def cancelar_orden(self, order_id: int):
        """Cancela una orden pendiente por su orderId."""
        try:
            self._submit(self._cancelar_orden_coro(order_id))
        except Exception as exc:
            logger.warning("IBConnector.cancelar_orden: %s", exc)

    async def _cancelar_orden_coro(self, order_id: int) -> None:
        for o in self._ib.orders():
            if o.orderId == order_id:
                self._ib.cancelOrder(o)
                logger.info("IBConnector: orden %d cancelada", order_id)
                return

    # ── Posiciones y PnL ──────────────────────────────────────────────────────

    def obtener_posiciones(self) -> list[dict]:
        """Lista de posiciones abiertas en la cuenta."""
        try:
            return self._submit(self._obtener_posiciones_coro())
        except Exception as exc:
            logger.warning("IBConnector.obtener_posiciones: %s", exc)
            return []

    async def _obtener_posiciones_coro(self) -> list[dict]:
        return [
            {
                "simbolo": pos.contract.localSymbol,
                "cantidad": int(pos.position),
                "costo_avg": float(pos.avgCost),
                "cuenta": pos.account,
            }
            for pos in self._ib.positions(self._cuenta)
        ]

    def obtener_pnl(self) -> dict:
        """PnL realizado y no realizado de la cuenta."""
        try:
            return self._submit(self._obtener_pnl_coro())
        except Exception as exc:
            logger.warning("IBConnector.obtener_pnl: %s", exc)
            return {"realizado": 0.0, "no_realizado": 0.0, "total": 0.0}

    async def _obtener_pnl_coro(self) -> dict:
        pnl_list = self._ib.pnl(self._cuenta)
        if pnl_list:
            p = pnl_list[0]
            real = float(p.realizedPnL or 0.0)
            no_real = float(p.unrealizedPnL or 0.0)
            return {"realizado": real, "no_realizado": no_real, "total": real + no_real}
        return {"realizado": 0.0, "no_realizado": 0.0, "total": 0.0}

    def saldo_cuenta(self) -> float:
        """Net Liquidation Value de la cuenta."""
        try:
            return self._submit(self._saldo_cuenta_coro())
        except Exception as exc:
            logger.warning("IBConnector.saldo_cuenta: %s", exc)
            return 0.0

    async def _saldo_cuenta_coro(self) -> float:
        for v in self._ib.accountValues(self._cuenta):
            if v.tag == "NetLiquidation" and v.currency == "USD":
                return float(v.value)
        return 0.0
