"""telegram_notifier — alertas remotas por Telegram para eventos críticos de ATLAS.

Canal adicional a los toasts de escritorio (core/notifier.py): mientras los toasts
solo se ven si hay sesión activa en el PC, Telegram llega al móvil del usuario en
cualquier lugar — necesario para operar desatendido.

Si `telegram.bot_token` / `telegram.chat_id` no están configurados en config.yaml,
las funciones no hacen nada (no rompen el ciclo de ATLAS).
"""
import logging
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import requests
import yaml

logger = logging.getLogger("ATLAS")

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
_API_URL  = "https://api.telegram.org/bot{token}/sendMessage"
_TIMEOUT  = 5


def _credenciales() -> tuple[str, str] | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        tg = cfg.get("telegram", {}) or {}
        token, chat_id = tg.get("bot_token", ""), tg.get("chat_id", "")
        if token and chat_id:
            return str(token), str(chat_id)
    except Exception as exc:
        logger.debug("telegram_notifier: error leyendo config: %s", exc)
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


def alertar_ib_desconectado(minutos: int):
    send_telegram(
        f"⚠️ <b>IB sigue desconectado</b>\n"
        f"Sin conexión a Interactive Brokers desde hace ~{minutos} min — "
        f"revisar IB Gateway"
    )


def resumen_diario(ops: int, wins: int, pnl: float, wr: float):
    icon = "📈" if pnl >= 0 else "📉"
    send_telegram(
        f"{icon} <b>Resumen del día — ATLAS</b>\n"
        f"Operaciones: {ops} ({wins} wins, WR {wr:.0f}%)\n"
        f"PnL del día: {'+' if pnl >= 0 else ''}{pnl:,.2f}"
    )


if __name__ == "__main__":
    print("Probando alerta Telegram...")
    ok = send_telegram("🤖 ATLAS — mensaje de prueba. Si lees esto, las alertas funcionan.")
    print("Enviado correctamente." if ok else "No se pudo enviar — revisa bot_token/chat_id en config.yaml")
