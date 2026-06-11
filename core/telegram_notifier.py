"""telegram_notifier — alertas remotas por Telegram para eventos críticos de ATLAS.

Canal adicional a los toasts de escritorio (core/notifier.py): mientras los toasts
solo se ven si hay sesión activa en el PC, Telegram llega al móvil del usuario en
cualquier lugar — necesario para operar desatendido.

Si `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` no están configurados en .env,
las funciones no hacen nada (no rompen el ciclo de ATLAS).
"""
import logging
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

logger = logging.getLogger("ATLAS")

_ENV_PATH = Path(__file__).parent.parent / ".env"
_API_URL  = "https://api.telegram.org/bot{token}/sendMessage"
_TIMEOUT  = 5


def _leer_env(clave: str) -> str:
    """Lee `clave=valor` de .env sin depender de python-dotenv (mismo patrón
    que tools/descargar_datos_databento.py)."""
    try:
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(clave):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception as exc:
        logger.debug("telegram_notifier: error leyendo .env: %s", exc)
    return ""


def _credenciales() -> tuple[str, str] | None:
    token, chat_id = _leer_env("TELEGRAM_BOT_TOKEN"), _leer_env("TELEGRAM_CHAT_ID")
    if token and chat_id:
        return token, chat_id
    return None


def send_telegram(mensaje: str) -> bool:
    """Envía `mensaje` al chat configurado. Retorna True si se envió, False si no
    hay credenciales o falló — nunca lanza excepción (no debe romper el ciclo)."""
    creds = _credenciales()
    if not creds:
        logger.debug("telegram_notifier: sin bot_token/chat_id configurados — omitido")
        return False
    token, chat_id = creds
    try:
        resp = requests.post(
            _API_URL.format(token=token),
            json={"chat_id": chat_id, "text": mensaje, "parse_mode": "HTML"},
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            logger.warning("telegram_notifier: API respondió %d — %s",
                           resp.status_code, resp.text[:200])
            return False
        return True
    except Exception as exc:
        logger.warning("telegram_notifier.send_telegram: %s", exc)
        return False


# ── Helpers de alto nivel — un mensaje formateado por tipo de evento ─────────

def alertar_reinicio(motivo: str, intento: int = 0):
    send_telegram(
        f"🔄 <b>ATLAS reiniciado</b>\nMotivo: {motivo}"
        + (f"\nReinicio #{intento} en la última hora" if intento else "")
    )


def alertar_circuit_breaker(losses: int, hasta: str):
    send_telegram(
        f"⛔ <b>Circuit breaker activado</b>\n"
        f"{losses} pérdidas consecutivas — nuevas entradas pausadas hasta las {hasta} UTC"
    )


def alertar_drawdown_maximo(dd: float, limite: float):
    send_telegram(
        f"🛑 <b>Drawdown máximo del día alcanzado</b>\n"
        f"PnL del día: ${dd:,.2f} (límite: ${limite:,.0f})\nNuevas entradas bloqueadas hasta mañana"
    )


# Motivos de cierre internos -> texto legible para la notificación
_MOTIVOS_CIERRE = {
    "WIN":                  "Take profit / stop alcanzado (ganancia)",
    "LOSS":                 "Take profit / stop alcanzado (pérdida)",
    "Auto-ObsidianContexto": "Contexto histórico (Obsidian) — régimen adverso para la estrategia",
    "Auto-CambioTendencia":  "Cambio de tendencia 1h en contra de la posición",
    "Auto-AlertaMacro":      "Presión macro bajista (correlación con índices)",
    "Auto-VolumenBajista":   "Volumen confirma reversión bajista",
    "Auto-SenalContraria":   "Señal contraria sostenida 3 ciclos seguidos",
}


def alertar_trade_abierto(trade_id: int, direccion: str, confianza: float,
                           estrategia: str, precio: float, stop: float, take: float,
                           razon: str = "", regimen: str = "?", tamano: float = 1):
    icon = "🟢" if direccion == "BUY" else "🔴"
    msg = (
        f"{icon} <b>Op #{trade_id} abierta — {direccion}</b>\n"
        f"Estrategia: {estrategia} | Confianza: {confianza:.0%}\n"
        f"Régimen: {regimen} | Tamaño: {tamano:g}\n"
        f"Entrada: {precio:,.2f}\n"
        f"Stop: {stop:,.2f} | Take: {take:,.2f}"
    )
    if razon:
        msg += f"\nRazón: {razon}"
    send_telegram(msg)


def alertar_trade_cerrado(trade_id: int, direccion: str, motivo: str,
                           estrategia: str, precio_entrada: float,
                           precio_salida: float, pnl: float,
                           razon_cierre: str = "", duracion_min: int = 0):
    icon = "✅" if pnl >= 0 else "❌"
    motivo_legible = _MOTIVOS_CIERRE.get(motivo, motivo)
    msg = (
        f"{icon} <b>Op #{trade_id} cerrada — {direccion}</b>\n"
        f"Motivo: {motivo_legible}\n"
        f"Estrategia: {estrategia}"
    )
    if duracion_min:
        horas, mins = divmod(duracion_min, 60)
        dur_str = f"{horas}h {mins}min" if horas else f"{mins}min"
        msg += f" | Duración: {dur_str}"
    msg += (
        f"\nEntrada: {precio_entrada:,.2f} → Salida: {precio_salida:,.2f}\n"
        f"PnL: {'+' if pnl >= 0 else ''}{pnl:,.2f} pts"
    )
    if razon_cierre:
        msg += f"\nDetalle: {razon_cierre}"
    send_telegram(msg)


def alertar_ib_desconectado(minutos: int):
    send_telegram(
        f"⚠️ <b>IB sigue desconectado</b>\n"
        f"Sin conexión a Interactive Brokers desde hace ~{minutos} min — "
        f"revisar IB Gateway"
    )


def alertar_check_trades_bloqueado(segundos: int):
    send_telegram(
        f"🚨 <b>check_open_trades bloqueado</b>\n"
        f"El monitoreo de operaciones abiertas no respondió en {segundos}s — "
        f"posiciones abiertas sin stop/take vigilado. Revisar ATLAS."
    )


def resumen_diario(ops: int, wins: int, pnl: float, wr: float):
    icon = "📈" if pnl >= 0 else "📉"
    send_telegram(
        f"{icon} <b>Resumen del día — ATLAS</b>\n"
        f"Operaciones: {ops} ({wins} wins, WR {wr:.0f}%)\n"
        f"PnL del día: {'+' if pnl >= 0 else ''}{pnl:,.2f}"
    )


def resumen_semanal(d: dict):
    """Versión condensada del reporte semanal completo (que se guarda en
    storage/reports/ y Obsidian) — el .txt completo supera el límite de 4096
    caracteres de Telegram, así que aquí solo van los datos clave. `d` es el
    dict que retorna ReportGenerator.resumen_telegram()."""
    icon = "📈" if d["pnl_semana"] >= 0 else "📉"
    pf_str = f"{d['pf']:.2f}" if d["pf"] != float("inf") else "inf"
    send_telegram(
        f"{icon} <b>Reporte semanal — ATLAS (Semana #{d['semana_n']})</b>\n"
        f"Operaciones: {d['ops']} ({d['wins']} wins, WR {d['wr']:.0f}%)\n"
        f"Profit factor: {pf_str} | PnL semana: "
        f"{'+' if d['pnl_semana'] >= 0 else ''}{d['pnl_semana']:,.2f}\n"
        f"PnL acumulado: {'+' if d['pnl_total'] >= 0 else ''}{d['pnl_total']:,.2f}\n"
        f"Tendencia: {d['tendencia']}\n"
        f"Criterios demo (Nv1): {d['n1']}/{d['total1']} | "
        f"real (Nv2): {d['n2']}/{d['total2']}\n"
        f"<i>Reporte completo guardado en storage/reports/ y Obsidian.</i>"
    )


if __name__ == "__main__":
    print("Probando alerta Telegram...")
    ok = send_telegram("🤖 ATLAS — mensaje de prueba. Si lees esto, las alertas funcionan.")
    print("Enviado correctamente." if ok else "No se pudo enviar — revisa TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID en .env")
