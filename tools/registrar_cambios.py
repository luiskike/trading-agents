"""Registra los cambios del proyecto (commits git) en el vault Obsidian.

Cada commit de trading-agents queda como entrada en Wiki/cambios-del-sistema.md
junto con un snapshot del rendimiento acumulado (ops cerradas, win rate, PF)
al momento de registrarlo. Eso permite responder después la pregunta que hoy
no tiene datos: ¿este cambio del sistema mejoró o empeoró los resultados?
(las notas de bugs en Lecciones/ eran manuales y solo cubrían incidentes).

Idempotente: guarda el último hash registrado en storage/cambios_state.json
y solo añade commits nuevos. Pensado para correr a diario desde el scheduler
y poderse lanzar a mano (backfill completo en la primera corrida).
"""

import json
import logging
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

logger = logging.getLogger("ATLAS")

_REPO = Path(__file__).parent.parent
_CFG_PATH = _REPO / "config.yaml"
_STATE_PATH = _REPO / "storage" / "cambios_state.json"
_MAX_ARCHIVOS_LISTADOS = 8


def _vault_path() -> Path | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        if cfg.get("obsidian", {}).get("activo", False):
            return Path(cfg["obsidian"]["vault_path"])
    except Exception:
        pass
    return None


def _git(*args) -> str:
    out = subprocess.run(
        ["git", "-C", str(_REPO), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()}")
    return out.stdout


def _leer_estado() -> dict:
    try:
        return json.loads(_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_estado(estado: dict):
    _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _STATE_PATH.write_text(json.dumps(estado, indent=2), encoding="utf-8")


def _commits_nuevos(desde_hash: str | None) -> list[dict]:
    """Commits posteriores a desde_hash (o todos), del más viejo al más nuevo."""
    rango = f"{desde_hash}..HEAD" if desde_hash else "HEAD"
    sep = "\x1e"
    try:
        raw = _git("log", "--reverse", f"--format={sep}%h|%cI|%s", rango)
    except RuntimeError as exc:
        # desde_hash puede no existir tras un rebase/clone — backfill completo
        logger.warning("registrar_cambios: rango %s falló (%s) — log completo", rango, exc)
        raw = _git("log", "--reverse", f"--format={sep}%h|%cI|%s", "HEAD")
    commits = []
    for bloque in raw.split(sep):
        bloque = bloque.strip()
        if not bloque:
            continue
        hash_, fecha_iso, asunto = bloque.split("|", 2)
        archivos = _git("show", "--name-only", "--format=", hash_).split()
        commits.append(
            {
                "hash": hash_,
                "fecha": fecha_iso[:10],
                "asunto": asunto.strip(),
                "archivos": archivos,
            }
        )
    return commits


def _snapshot_rendimiento() -> str:
    """Línea con el estado acumulado de trades al momento de registrar."""
    try:
        from data.db import connect

        with connect() as conn:
            n, wins, gw, gl = conn.execute(
                "SELECT COUNT(*), SUM(pnl > 0), "
                "SUM(CASE WHEN pnl > 0 THEN pnl ELSE 0 END), "
                "SUM(CASE WHEN pnl <= 0 THEN pnl ELSE 0 END) "
                "FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
            ).fetchone()
        if not n:
            return "sin operaciones cerradas aún"
        wr = (wins or 0) / n * 100
        pf = (gw / abs(gl)) if gl else float("inf")
        return f"{n} ops cerradas | WR {wr:.0f}% | PF {pf:.2f}"
    except Exception as exc:
        logger.debug("registrar_cambios snapshot: %s", exc)
        return "snapshot no disponible"


def registrar() -> int:
    """Añade los commits nuevos al vault. Devuelve cuántos registró."""
    vault = _vault_path()
    if vault is None:
        logger.info("registrar_cambios: vault Obsidian inactivo")
        return 0

    estado = _leer_estado()
    commits = _commits_nuevos(estado.get("ultimo_hash"))
    if not commits:
        return 0

    destino = vault / "Wiki" / "cambios-del-sistema.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    if not destino.exists():
        destino.write_text(
            "# Cambios del sistema (automático)\n\n"
            "> Registro generado por tools/registrar_cambios.py a partir del\n"
            "> historial git de trading-agents. El snapshot de rendimiento\n"
            "> acompaña cada tanda para poder correlacionar cambios del código\n"
            "> con cambios en los resultados.\n",
            encoding="utf-8",
        )

    hoy = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lineas = [f"\n## Registrado {hoy} — {_snapshot_rendimiento()}\n"]
    for c in commits:
        archivos = c["archivos"][:_MAX_ARCHIVOS_LISTADOS]
        extra = (
            f" (+{len(c['archivos']) - len(archivos)} más)"
            if len(c["archivos"]) > len(archivos)
            else ""
        )
        lineas.append(f"### {c['fecha']} `{c['hash']}` — {c['asunto']}")
        if archivos:
            lineas.append(f"- Archivos: {', '.join(archivos)}{extra}")
        lineas.append("")

    with destino.open("a", encoding="utf-8") as f:
        f.write("\n".join(lineas))

    _guardar_estado(
        {
            "ultimo_hash": commits[-1]["hash"],
            "actualizado": hoy,
        }
    )
    logger.info(
        "registrar_cambios: %d commits registrados en Wiki/cambios-del-sistema.md (hasta %s)",
        len(commits),
        commits[-1]["hash"],
    )
    return len(commits)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    n = registrar()
    print(f"{n} commits registrados")
