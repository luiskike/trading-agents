"""Experimento de trailing stop: prueba niveles automáticamente y aprende el óptimo."""

import json
import logging
from datetime import UTC
from pathlib import Path

import yaml

logger = logging.getLogger("ATLAS")
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
# Los resultados acumulados por nivel son estado de runtime, NO configuración:
# viven en storage/ para que registrar cada trade no reescriba config.yaml
# (yaml.dump destruía todos los comentarios del archivo en cada cierre).
_RES_PATH = Path(__file__).parent.parent / "storage" / "trailing_resultados.json"

# Mínimo de ops por nivel para que una comparación tenga potencia estadística.
# Con std de PnL ~$300/trade, el error estándar de la media a n<30 (±$55) se traga
# cualquier diferencia plausible entre niveles → declarar "ganador" sería ajustar ruido.
# El backtest (training/backtest_trailing_niveles.py, 26k ops) ya zanjó la pregunta:
# el nivel apenas mueve la expectativa ($0.45/op de rango). Por eso el modo pasa a 'fijo'.
_MIN_OPS_CONCLUYENTE = 30


def _leer_cfg() -> dict:
    return yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))


def _guardar_cfg(cfg: dict) -> None:
    _CFG_PATH.write_text(
        yaml.dump(cfg, allow_unicode=True, default_flow_style=False), encoding="utf-8"
    )


def leer_resultados() -> dict:
    """Resultados acumulados por nivel. Migra una sola vez desde
    config.yaml → trailing_stop.resultados si el JSON aún no existe."""
    try:
        if _RES_PATH.exists():
            return json.loads(_RES_PATH.read_text(encoding="utf-8"))
        res = _leer_cfg().get("trailing_stop", {}).get("resultados", {}) or {}
        if res:
            _guardar_resultados(res)
            logger.info("Experimentador: resultados migrados de config.yaml a %s", _RES_PATH.name)
        return res
    except Exception as exc:
        logger.error("leer_resultados: %s", exc)
        return {}


def _guardar_resultados(res: dict) -> None:
    _RES_PATH.parent.mkdir(parents=True, exist_ok=True)
    _RES_PATH.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")


class TrailingExperimentador:
    # ── get_nivel_actual ──────────────────────────────────────────────────────

    def get_nivel_actual(self) -> int:
        """Nivel de trailing en pts a usar en la próxima operación."""
        try:
            ts = _leer_cfg().get("trailing_stop", {})
            return int(ts.get("nivel_actual", 100))
        except Exception:
            return 100

    # ── registrar_resultado ───────────────────────────────────────────────────

    def registrar_resultado(
        self, trade_id: int, nivel: int, pnl: float, max_ganancia: float
    ) -> None:
        """
        Acumula resultado de una op en storage/trailing_resultados.json.

        max_ganancia: puntos máximos a favor alcanzados durante la op.
        """
        try:
            res = leer_resultados()
            key = f"nivel_{nivel}"
            bucket = res.setdefault(
                key,
                {
                    "ops": 0,
                    "pnl_total": 0.0,
                    "pnl_promedio": 0.0,
                    "max_ganancia_total_pts": 0.0,
                    "ganancia_capturada_pct": 0.0,
                },
            )

            bucket["ops"] += 1
            bucket["pnl_total"] = round(bucket["pnl_total"] + pnl, 2)
            bucket["pnl_promedio"] = round(bucket["pnl_total"] / bucket["ops"], 2)
            bucket["max_ganancia_total_pts"] = round(
                bucket["max_ganancia_total_pts"] + max(0.0, max_ganancia), 2
            )

            # % de la ganancia máxima que se capturó (acumulado / acumulado).
            # Solo es interpretable cuando es positivo: por debajo de -100% el numerador
            # (PnL neto) es más negativo que toda la excursión favorable (stop completo),
            # lo que producía valores basura (-648%). Lo acotamos en -100% para no emitir
            # ruido; la métrica de decisión real es pnl_promedio (expectativa).
            pnl_pts_acc = bucket["pnl_total"] / 2.0  # MNQ ~$2/punto
            max_pts_acc = bucket["max_ganancia_total_pts"]
            pct = (pnl_pts_acc / max_pts_acc * 100) if max_pts_acc > 0 else 0.0
            bucket["ganancia_capturada_pct"] = round(max(pct, -100.0), 1)

            res[key] = bucket
            _guardar_resultados(res)

            logger.info(
                "Experimentador: nivel %d pts — op #%d | pnl $%+.2f | "
                "max %.0f pts | capturado %.1f%%",
                nivel,
                trade_id,
                pnl,
                max(0.0, max_ganancia),
                bucket["ganancia_capturada_pct"],
            )
        except Exception as exc:
            logger.error("TrailingExperimentador.registrar_resultado: %s", exc)

    # ── siguiente_nivel ───────────────────────────────────────────────────────

    def siguiente_nivel(self) -> None:
        """Si el nivel actual tiene ops suficientes, avanza al siguiente."""
        try:
            cfg = _leer_cfg()
            ts = cfg.get("trailing_stop", {})
            if ts.get("modo") == "fijo":
                return  # experimento cerrado: nivel fijado por backtest, no avanzar
            nivel = int(ts.get("nivel_actual", 100))
            niveles = [int(n) for n in ts.get("niveles_prueba", [100])]
            ops_req = int(ts.get("ops_por_nivel", 3))
            res = leer_resultados()

            ops_actuales = res.get(f"nivel_{nivel}", {}).get("ops", 0)
            if ops_actuales < ops_req:
                return

            idx = niveles.index(nivel) if nivel in niveles else -1
            if idx == -1 or idx >= len(niveles) - 1:
                return  # ya en el último nivel

            nuevo = niveles[idx + 1]
            ts["nivel_actual"] = nuevo
            cfg["trailing_stop"] = ts
            _guardar_cfg(cfg)
            logger.info(
                "Experimentador: cambiando trailing a %d pts (nivel %d/%d)",
                nuevo,
                idx + 2,
                len(niveles),
            )
        except Exception as exc:
            logger.error("TrailingExperimentador.siguiente_nivel: %s", exc)

    # ── generar_conclusion ────────────────────────────────────────────────────

    def generar_conclusion(self) -> dict | None:
        """
        Si todos los niveles tienen ops_por_nivel ops, calcula el ganador.
        Retorna None si el experimento no está completo aún.
        """
        try:
            ts = _leer_cfg().get("trailing_stop", {})
            niveles = [int(n) for n in ts.get("niveles_prueba", [])]
            ops_req = int(ts.get("ops_por_nivel", 3))
            res = leer_resultados()

            for n in niveles:
                if res.get(f"nivel_{n}", {}).get("ops", 0) < ops_req:
                    return None  # incompleto

            # Nivel con mejor pnl_promedio
            mejor_pnl = max(
                niveles, key=lambda n: res.get(f"nivel_{n}", {}).get("pnl_promedio", -9999)
            )
            # Nivel que captura mayor % de ganancia máxima
            mejor_capt = max(
                niveles, key=lambda n: res.get(f"nivel_{n}", {}).get("ganancia_capturada_pct", 0)
            )

            ganador = mejor_pnl  # prioridad: PnL real

            # ¿Tiene potencia la comparación? Sin un mínimo de ops por nivel, la
            # diferencia es indistinguible del ruido y no debe declararse ganador.
            min_ops = min(res.get(f"nivel_{n}", {}).get("ops", 0) for n in niveles)
            concluyente = min_ops >= _MIN_OPS_CONCLUYENTE
            if concluyente:
                justificacion = (
                    f"Nivel {ganador} pts obtuvo el mejor PnL promedio "
                    f"(${res[f'nivel_{ganador}']['pnl_promedio']:+.2f}) con ≥{_MIN_OPS_CONCLUYENTE} "
                    "ops por nivel."
                )
            else:
                justificacion = (
                    f"NO CONCLUYENTE: solo {min_ops} ops en el nivel más flojo (mín "
                    f"{_MIN_OPS_CONCLUYENTE}). Con std ~$300/trade la diferencia es ruido. "
                    "La decisión del trailing se toma por backtest "
                    "(training/backtest_trailing_niveles.py), no por este experimento en vivo."
                )

            return {
                "ganador": ganador,
                "concluyente": concluyente,
                "mejor_pnl": mejor_pnl,
                "mejor_captura": mejor_capt,
                "datos": {f"nivel_{n}": res[f"nivel_{n}"] for n in niveles},
                "justificacion": justificacion,
            }
        except Exception as exc:
            logger.error("TrailingExperimentador.generar_conclusion: %s", exc)
            return None

    # ── guardar_en_obsidian ───────────────────────────────────────────────────

    def guardar_en_obsidian(self, conclusion: dict) -> None:
        """Escribe Wiki/trailing-stop-resultados.md con tabla comparativa."""
        try:
            cfg = _leer_cfg()
            obs = cfg.get("obsidian", {})
            if not obs.get("activo"):
                return
            vault = Path(obs["vault_path"])
            wiki = vault / "Wiki"
            wiki.mkdir(parents=True, exist_ok=True)

            ganador = conclusion["ganador"]
            datos = conclusion["datos"]

            filas = []
            for key, d in sorted(datos.items()):
                nivel = key.replace("nivel_", "")
                marca = " ← GANADOR" if int(nivel) == ganador else ""
                filas.append(
                    f"| {nivel} pts | {d['ops']} | "
                    f"${d['pnl_promedio']:+.2f} | "
                    f"{d['ganancia_capturada_pct']:.1f}% |"
                    f"{marca}"
                )

            from datetime import datetime

            ahora = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

            contenido = f"""# Trailing Stop — Resultados del Experimento

> Generado: {ahora}

## Tabla comparativa

| Nivel | Ops | PnL promedio | Ganancia capturada | Notas |
|-------|-----|-------------|-------------------|-------|
{chr(10).join(filas)}

## Conclusión

**Nivel óptimo encontrado: {ganador} pts**

{conclusion["justificacion"]}

- Mejor PnL promedio: nivel {conclusion["mejor_pnl"]} pts
- Mejor captura de ganancia: nivel {conclusion["mejor_captura"]} pts

## Próximo paso

Actualizar `config.yaml → trailing_stop.nivel_actual: {ganador}`
y cambiar `modo: fijo` para dejar de experimentar.
"""
            ruta = wiki / "trailing-stop-resultados.md"
            ruta.write_text(contenido, encoding="utf-8")
            logger.info("Experimentador: resultados guardados en Obsidian → %s", ruta.name)
        except Exception as exc:
            logger.error("TrailingExperimentador.guardar_en_obsidian: %s", exc)

    # ── experimento_completo ──────────────────────────────────────────────────

    def experimento_completo(self) -> bool:
        """True si todos los niveles ya tienen ops_por_nivel operaciones."""
        try:
            ts = _leer_cfg().get("trailing_stop", {})
            niveles = [int(n) for n in ts.get("niveles_prueba", [])]
            ops_req = int(ts.get("ops_por_nivel", 3))
            res = leer_resultados()
            return all(res.get(f"nivel_{n}", {}).get("ops", 0) >= ops_req for n in niveles)
        except Exception:
            return False
