import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    from plyer import notification as _notif
    _PLYER_OK = True
except Exception:
    _PLYER_OK = False


def _toast(title: str, message: str, timeout: int = 8):
    if not _PLYER_OK:
        print(f"[NOTIF] {title} — {message}")
        return
    try:
        _notif.notify(
            title=title,
            message=message,
            app_name="ATLAS Trading",
            timeout=timeout,
        )
    except Exception as exc:
        print(f"[NOTIF-ERROR] {exc} | {title} — {message}")


def notify_signal(direction: str, confidence: float, strategy: str, price: float,
                  stop: float = 0.0):
    title = f"ATLAS — Nueva señal {direction}"
    conf_pct = int(confidence * 100) if confidence <= 1 else int(confidence)
    message = (
        f"{strategy} detectó entrada. Precio: {price:,.0f}\n"
        f"Confianza: {conf_pct}%"
        + (f" | Stop: {stop:,.0f}" if stop else "")
    )
    _toast(title, message)


def notify_trade_closed(pnl: float, result: str, trade_id: int, strategy: str = ""):
    icon = "✅" if result == "WIN" else "❌"
    title = f"ATLAS — Operación cerrada {icon} {result}"
    sign = "+" if pnl >= 0 else ""
    message = f"Op #{trade_id} cerrada | PnL: {sign}${pnl:.2f}"
    if strategy:
        message += f" | {strategy}"
    _toast(title, message)


def notify_model_updated(old_acc: float, new_acc: float):
    arrow = "▲" if new_acc >= old_acc else "▼"
    title = "ATLAS — Modelo actualizado"
    message = f"Accuracy: {old_acc:.1%} → {new_acc:.1%} {arrow}"
    _toast(title, message)


def notify_market_open():
    _toast("ATLAS — Mercado abierto", "NQ abrió. Sistema activado.")


if __name__ == "__main__":
    print("Probando notificaciones...")
    notify_signal("BUY", 0.74, "VWAP", 29558, stop=29362)
    notify_trade_closed(147.0, "WIN", 47, "VWAP")
    notify_model_updated(0.55, 0.573)
    notify_market_open()
    print("Notificaciones enviadas.")
