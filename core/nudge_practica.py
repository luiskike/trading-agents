"""Empujón diario de práctica deliberada — ataca el cuello de botella real del rumbo.

Las compuertas de las Fases A-C (docs/rumbo.md) son de USO, no de código: el
Profesor, el reporte semanal y el currículo solo aprenden si el humano registra
decisiones. Este módulo manda un recordatorio por Telegram antes de la apertura
de NQ los días de semana en que aún no hay decisiones registradas, con la racha
real leída de decisiones_profesor.

Se desactiva con `profesor.nudge_practica: false` en config.yaml.
"""

import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

from data.db import connect

logger = logging.getLogger("ATLAS")
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"


def _nudge_activo() -> bool:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        return bool(cfg.get("profesor", {}).get("nudge_practica", True))
    except Exception:
        return True


def _stats_practica(ahora: datetime) -> dict:
    """Lee decisiones_profesor: cuántas hoy, cuántas en 7 días, días sin practicar.
    SOLO cuenta al alumno humano — las decisiones del motor (autor='atlas') no son
    práctica tuya y no deben silenciar el recordatorio."""
    hoy = ahora.strftime("%Y-%m-%d")
    hace_7d = ahora.timestamp() - 7 * 86400
    desde_7d = datetime.fromtimestamp(hace_7d, UTC).isoformat()
    filtro = " AND autor = 'humano'"
    with connect() as conn:
        try:
            conn.execute("SELECT autor FROM decisiones_profesor LIMIT 1")
        except Exception:
            filtro = ""  # tabla vieja sin columna autor: todas son humanas
        n_hoy = conn.execute(
            f"SELECT COUNT(*) FROM decisiones_profesor WHERE ts_utc LIKE ?{filtro}",
            (hoy + "%",),
        ).fetchone()[0]
        n_7d = conn.execute(
            f"SELECT COUNT(*) FROM decisiones_profesor WHERE ts_utc >= ?{filtro}",
            (desde_7d,),
        ).fetchone()[0]
        ultima = conn.execute(
            f"SELECT MAX(ts_utc) FROM decisiones_profesor WHERE 1=1{filtro}"
        ).fetchone()[0]
    dias_sin = None
    if ultima:
        try:
            ts = datetime.fromisoformat(ultima)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            dias_sin = max(0, int((ahora - ts).total_seconds() // 86400))
        except Exception:
            dias_sin = None
    return {"hoy": n_hoy, "semana": n_7d, "dias_sin": dias_sin, "ultima": ultima}


def mensaje_nudge(stats: dict, ahora: datetime) -> str | None:
    """Compone el mensaje del empujón, o None si no toca (finde / ya practicó hoy).

    Pura (sin I/O) para poder testearla con stats sintéticas.
    """
    if ahora.weekday() >= 5:  # sábado/domingo: no hay sesión regular
        return None
    if stats["hoy"] > 0:
        return None  # ya registró hoy — el hábito va solo, no estorbar

    if stats["ultima"] is None:
        return (
            "🎓 <b>NQ abre pronto.</b> Aún no has registrado ninguna decisión con el "
            "Profesor — la primera es la que arranca el hábito.\n"
            "Meta de hoy: UNA tesis con dirección, invalidación y objetivo.\n"
            "Abre la app del Profesor junto a TradingView y regístrala."
        )
    if stats["dias_sin"] is not None and stats["dias_sin"] >= 2:
        return (
            f"🎓 <b>NQ abre pronto.</b> Llevas {stats['dias_sin']} días sin registrar "
            "decisiones — el reporte semanal y el currículo solo aprenden si practicas.\n"
            "Meta de hoy: 1 tesis (dirección, invalidación, objetivo, R:R)."
        )
    plural = "decisiones registradas" if stats["semana"] != 1 else "decisión registrada"
    return (
        f"🎓 <b>NQ abre pronto.</b> Esta semana llevas {stats['semana']} {plural}. "
        "Hoy aún ninguna — registra tu tesis antes de entrar al mercado, no después."
    )


def enviar_nudge() -> bool:
    """Job diario (llamado por background_engine antes de la apertura ET).
    Retorna True si mandó el mensaje."""
    if not _nudge_activo():
        return False
    ahora = datetime.now(UTC)
    msg = mensaje_nudge(_stats_practica(ahora), ahora)
    if not msg:
        return False
    from core.telegram_notifier import send_telegram

    enviado = send_telegram(msg)
    logger.info("nudge_practica: %s", "enviado" if enviado else "no enviado (sin credenciales)")
    return enviado


if __name__ == "__main__":
    # Consola Windows puede ser cp1252: no reventar por el emoji del mensaje
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ahora = datetime.now(UTC)
    stats = _stats_practica(ahora)
    print("stats:", stats)
    print("mensaje:", mensaje_nudge(stats, ahora) or "(no toca hoy)")
