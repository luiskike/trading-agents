"""IBConnector — interfaz con Interactive Brokers via ib_insync."""
import asyncio
import concurrent.futures
import math
import logging
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from ib_insync import IB, Future, MarketOrder

logger = logging.getLogger("ATLAS")


def _ensure_event_loop() -> None:
    """ib_insync requiere un event loop en el thread llamante.
    En ThreadPoolExecutor Python 3.10+ no hay loop por defecto."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("loop closed")
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


class IBConnector:
    """Conector a IB Gateway / TWS para paper o live trading."""

    def __init__(self, host: str = "127.0.0.1", puerto: int = 4002,
                 client_id: int = 1, cuenta: str = ""):
        self._ib       = IB()
        self._host     = host
        self._puerto   = puerto
        self._client_id = client_id
        self._cuenta   = cuenta
        self._contratos: dict[str, object] = {}  # caché symbol → contrato calificado
        self._precio_cache: float | None = None  # último precio exitoso (fallback timeout)

    # ── Conexión ──────────────────────────────────────────────────────────────

    def conectar(self) -> bool:
        """Conecta a IB Gateway. Retorna True si la conexión fue exitosa."""
        try:
            self._ib.connect(
                self._host, self._puerto,
                clientId=self._client_id,
                timeout=10,
                readonly=False,
            )
            # Datos diferidos disponibles sin suscripción de mercado
            self._ib.reqMarketDataType(3)
            cuentas = self._ib.managedAccounts()
            if not self._cuenta and cuentas:
                self._cuenta = cuentas[0]
            logger.info("IBConnector: conectado %s:%s cuenta=%s",
                        self._host, self._puerto, self._cuenta)
            # Popular el caché con el primer precio antes del primer ciclo del scheduler
            precio_inicial = self._obtener_precio_interno("MNQ")
            if precio_inicial:
                logger.info("IB precio inicial: %.2f", precio_inicial)
            return True
        except Exception as exc:
            logger.error("IBConnector.conectar: %s", exc)
            return False

    def desconectar(self):
        """Desconecta de IB Gateway limpiamente."""
        if self._ib.isConnected():
            self._ib.disconnect()
            logger.info("IBConnector: desconectado")

    @property
    def conectado(self) -> bool:
        return self._ib.isConnected()

    # ── Contrato ──────────────────────────────────────────────────────────────

    def _front_month(self, symbol: str):
        """Devuelve el contrato de futuros del vencimiento más próximo."""
        if symbol in self._contratos:
            return self._contratos[symbol]
        gen = Future(symbol, exchange="CME", currency="USD")
        detalles = self._ib.reqContractDetails(gen)
        if not detalles:
            raise ValueError(f"Sin detalles de contrato para {symbol}")
        detalles.sort(key=lambda d: d.contract.lastTradeDateOrContractMonth)
        contrato = detalles[0].contract
        self._contratos[symbol] = contrato
        logger.debug("IBConnector: front month %s = %s (%s)",
                     symbol, contrato.localSymbol,
                     contrato.lastTradeDateOrContractMonth)
        return contrato

    # ── Precio ────────────────────────────────────────────────────────────────

    def obtener_precio(self, symbol: str = "MNQ") -> float | None:
        """Wrapper con timeout 3s para no bloquear el scheduler.
        Delega a _obtener_precio_interno en un thread separado.
        Si no responde en 3s devuelve el último precio en caché.

        IMPORTANTE: no usar 'with ThreadPoolExecutor as ex' porque su __exit__
        llama shutdown(wait=True) y bloquea aunque el future ya haya expirado.
        """
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(self._obtener_precio_interno, symbol)
            return future.result(timeout=3)
        except concurrent.futures.TimeoutError:
            if self._precio_cache is None:
                logger.warning("IBConnector.obtener_precio: timeout 3s — sin caché, fallback yfinance")
            else:
                logger.warning("IBConnector.obtener_precio: timeout 3s — usando caché %.2f",
                               self._precio_cache)
            return self._precio_cache  # None → yfinance_loader usa yfinance
        except Exception as exc:
            logger.warning("IBConnector.obtener_precio: %s — usando caché", exc)
            return self._precio_cache
        finally:
            executor.shutdown(wait=False)  # no esperar al thread IB colgado

    def _obtener_precio_interno(self, symbol: str) -> float | None:
        """Lógica real de obtención de precio vía ib_insync.
        Se ejecuta en thread propio; actualiza self._precio_cache si tiene éxito."""
        _ensure_event_loop()
        try:
            contrato = self._front_month(symbol)
            ticker = self._ib.reqMktData(contrato, "", False, False)
            self._ib.sleep(2)

            def _v(x):
                return x if x is not None and not math.isnan(x) and x > 0 else None

            precio = _v(ticker.last) or _v(ticker.close) or _v(ticker.bid)
            try:
                self._ib.cancelMktData(contrato)
            except Exception:
                pass  # reqId puede no existir si el thread fue interrumpido; IB libera el slot solo

            if precio:
                es_primer_precio = self._precio_cache is None
                self._precio_cache = float(precio)
                if es_primer_precio:
                    logger.info("IB precio inicial (tick): %.2f", self._precio_cache)
                return self._precio_cache

            # Fallback: última barra de 5 minutos
            barras = self._ib.reqHistoricalData(
                contrato, endDateTime="", durationStr="1 D",
                barSizeSetting="5 mins", whatToShow="TRADES",
                useRTH=False, formatDate=1)
            if barras:
                es_primer_precio = self._precio_cache is None
                self._precio_cache = float(barras[-1].close)
                if es_primer_precio:
                    logger.info("IB precio inicial (barra): %.2f", self._precio_cache)
                return self._precio_cache

        except Exception as exc:
            logger.warning("IBConnector._obtener_precio_interno: %s", exc)
        return None

    # ── Órdenes ───────────────────────────────────────────────────────────────

    def colocar_orden(self, direccion: str, cantidad: int = 1,
                      symbol: str = "MNQ") -> int | None:
        """
        Coloca una orden de mercado BUY o SELL.
        Retorna el orderId de IB o None si falla.
        """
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
            logger.info("IBConnector: orden %s %d %s orderId=%s estado=%s",
                        direccion, cantidad, symbol,
                        trade.order.orderId, trade.orderStatus.status)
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
                        "order_id":    order_id,
                        "precio_fill": float(fill.execution.price),
                        "cantidad":    int(fill.execution.shares),
                        "tiempo":      str(fill.execution.time),
                        "comision":    float(fill.commissionReport.commission),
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
                    "simbolo":   pos.contract.localSymbol,
                    "cantidad":  int(pos.position),
                    "costo_avg": float(pos.avgCost),
                    "cuenta":    pos.account,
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
                real   = float(p.realizedPnL   or 0.0)
                no_real = float(p.unrealizedPnL or 0.0)
                return {
                    "realizado":    real,
                    "no_realizado": no_real,
                    "total":        real + no_real,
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
