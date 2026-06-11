"""Consulta el vault de Obsidian para enriquecer las decisiones de los agentes."""
import re
import time
import logging
import yaml
from pathlib import Path

logger = logging.getLogger("ATLAS")
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"

_CACHE_TTL = 300  # segundos — alineado con el TTL del prompt cache de Claude


def _vault_path() -> Path | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        if cfg.get("obsidian", {}).get("activo"):
            return Path(cfg["obsidian"]["vault_path"])
    except Exception:
        pass
    return None


class ObsidianConsultor:
    # Cache a nivel de clase: todas las instancias comparten las mismas entradas.
    # Necesario porque signal_agent y background_engine crean una instancia nueva
    # en cada ciclo de 60s — un cache de instancia sería inútil.
    _cache: dict[str, dict] = {}  # key → {"result": ..., "ts": float}

    def __init__(self):
        self._vault = _vault_path()

    def _cached(self, key: str, fn):
        """Devuelve resultado cacheado si existe y no expiró; si no, ejecuta fn()."""
        entry = ObsidianConsultor._cache.get(key)
        if entry and (time.monotonic() - entry["ts"]) < _CACHE_TTL:
            return entry["result"]
        result = fn()
        ObsidianConsultor._cache[key] = {"result": result, "ts": time.monotonic()}
        logger.debug("ObsidianConsultor: cache miss → %s", key)
        return result

    @property
    def disponible(self) -> bool:
        return self._vault is not None and self._vault.exists()

    # ── patron_similar ────────────────────────────────────────────────────────

    def patron_similar(self, direccion: str, regimen: str,
                       hora: int | None = None) -> dict:
        """Win rate histórico de ops con misma dirección y régimen."""
        return self._cached(
            f"patron:{direccion}:{regimen}",
            lambda: self._patron_similar_impl(direccion, regimen))

    # Cuántas ops recientes usar para el win rate (evita que early wins inflen el WR)
    RECENCY_WINDOW = 5
    RECENCY_MIN    = 3  # mínimo para que el ajuste sea válido; si hay menos → neutro

    def _patron_similar_impl(self, direccion: str, regimen: str) -> dict:
        resultado = {"total_ops": 0, "wins": 0, "losses": 0,
                     "win_rate": 0.0, "leccion": ""}
        if not self.disponible:
            return resultado

        ops_dir = self._vault / "Operaciones"
        if not ops_dir.exists():
            return resultado

        # Recopilar todas las ops que coinciden (orden cronológico por nombre de archivo)
        ops_matches = []
        for md in sorted(ops_dir.glob("*.md")):
            try:
                texto = md.read_text(encoding="utf-8")

                # Filtrar por dirección
                dir_match = re.search(
                    r'\|\s*Direcci[oó]n\s*\|\s*(\w+)\s*\|', texto)
                if not dir_match:
                    tags = re.search(r'## Tags\s*\n(.*)', texto)
                    if not tags or f"#{direccion}" not in tags.group(1):
                        continue
                elif dir_match.group(1).upper() != direccion.upper():
                    continue

                # Filtrar por régimen
                if regimen not in texto:
                    continue

                res_match = re.search(
                    r'\|\s*Resultado\s*\|\s*\*\*(WIN|LOSS)\*\*\s*\|', texto)
                res = res_match.group(1) if res_match else None

                lec_match = re.search(
                    r"## Lecci[oó]n aprendida\s*\n(.*?)(?=\n##|\Z)",
                    texto, re.DOTALL)
                leccion = lec_match.group(1).strip()[:200] if lec_match else ""

                ops_matches.append({"res": res, "leccion": leccion})

            except Exception:
                pass

        # Aplicar ventana de recencia: solo las últimas RECENCY_WINDOW ops
        recientes = ops_matches[-self.RECENCY_WINDOW:]

        # Sin muestra suficiente en notas recientes → usar stats acumuladas de
        # Wiki/rendimiento-regimenes.md (todo el histórico, sin ventana de
        # recencia) como mejor estimación disponible antes de caer a neutro.
        if len(recientes) < self.RECENCY_MIN:
            resultado["total_ops"] = len(recientes)
            resultado["win_rate"]  = 0.5
            if recientes and recientes[-1]["leccion"]:
                resultado["leccion"] = recientes[-1]["leccion"]

            acumulado = self.rendimiento_regimen(regimen, direccion)
            if acumulado["total_ops"] >= self.RECENCY_MIN:
                resultado["total_ops"] = acumulado["total_ops"]
                resultado["wins"]      = acumulado["wins"]
                resultado["losses"]    = acumulado["losses"]
                resultado["win_rate"]  = acumulado["win_rate"]
                logger.debug(
                    "ObsidianConsultor.patron_similar: pocas notas recientes "
                    "(%d), usando rendimiento-regimenes.md acumulado "
                    "(%d ops, WR %.0f%%)",
                    len(recientes), acumulado["total_ops"], acumulado["win_rate"] * 100)

            return resultado

        for op in recientes:
            resultado["total_ops"] += 1
            if op["res"] == "WIN":
                resultado["wins"] += 1
            elif op["res"] == "LOSS":
                resultado["losses"] += 1
            if op["leccion"]:
                resultado["leccion"] = op["leccion"]

        resultado["win_rate"] = resultado["wins"] / resultado["total_ops"]
        return resultado

    # ── rendimiento_regimen ───────────────────────────────────────────────────

    def rendimiento_regimen(self, regimen: str, direccion: str) -> dict:
        """Stats acumuladas (todo el histórico) de Wiki/rendimiento-regimenes.md
        para (régimen, dirección) — mantenidas automáticamente por
        ATLASProfesor en cada cierre de operación."""
        return self._cached(
            f"rendimiento:{regimen}:{direccion}",
            lambda: self._rendimiento_regimen_impl(regimen, direccion))

    def _rendimiento_regimen_impl(self, regimen: str, direccion: str) -> dict:
        out = {"total_ops": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "pnl": 0.0}
        if not self.disponible:
            return out

        ruta = self._vault / "Wiki" / "rendimiento-regimenes.md"
        if not ruta.exists():
            return out

        try:
            import json
            texto = ruta.read_text(encoding="utf-8")
            m = re.search(r"<!--STATS:(.*?)-->", texto, re.DOTALL)
            if not m:
                return out
            stats = json.loads(m.group(1))
            v = stats.get(f"{regimen}|{direccion}")
            if not v:
                return out
            out["wins"]     = v.get("wins", 0)
            out["losses"]   = v.get("losses", 0)
            out["pnl"]      = v.get("pnl", 0.0)
            out["total_ops"] = out["wins"] + out["losses"]
            if out["total_ops"] > 0:
                out["win_rate"] = out["wins"] / out["total_ops"]
        except Exception as exc:
            logger.debug("ObsidianConsultor.rendimiento_regimen: %s", exc)

        return out

    # ── contexto_regimen ──────────────────────────────────────────────────────

    def contexto_regimen(self, regimen: str) -> dict:
        """Estrategias que funcionan y fallan para el régimen actual."""
        return self._cached(
            f"regimen:{regimen}",
            lambda: self._contexto_regimen_impl(regimen))

    def _contexto_regimen_impl(self, regimen: str) -> dict:
        out = {"funcionan": [], "fallan": [], "descripcion": ""}
        if not self.disponible:
            return out

        ruta = self._vault / "Wiki" / "regimenes-de-mercado.md"
        if not ruta.exists():
            return out

        try:
            texto = ruta.read_text(encoding="utf-8")
            sec = re.search(
                rf"## {re.escape(regimen)}\s*\n(.*?)(?=\n## |\Z)",
                texto, re.DOTALL)
            if not sec:
                return out
            section = sec.group(1)

            def _parse_list(header: str) -> list[str]:
                m = re.search(
                    rf"### {re.escape(header)}\s*\n(.*?)(?=\n###|\n##|\Z)",
                    section, re.DOTALL)
                if not m:
                    return []
                names = []
                for line in m.group(1).split("\n"):
                    raw = line.strip().lstrip("- ").strip()
                    raw = re.sub(r"\*\*|←.*|—.*|\(.*", "", raw).strip()
                    # Una línea puede listar varias estrategias separadas por
                    # comas ("- EMA, FirstPullback, ORB") en vez de una por
                    # bullet — sin este split quedaban como un solo nombre
                    # garabateado y la comparación EXACTA nunca matcheaba
                    # (encontrado el 2026-06-08 con validar_obsidian.py).
                    for part in raw.split(","):
                        name = part.strip().upper()
                        if name and not name.startswith("#"):
                            names.append(name)
                return names

            out["funcionan"]   = _parse_list("Estrategias que funcionan")
            out["fallan"]      = _parse_list("Estrategias que fallan")

            que = re.search(
                r"### Qu[eé] hacer.*?\n(.*?)(?=\n###|\n##|\Z)",
                section, re.DOTALL)
            if que:
                out["descripcion"] = que.group(1).strip()[:300]

        except Exception as exc:
            logger.debug("ObsidianConsultor.contexto_regimen: %s", exc)

        return out

    # ── contexto_modo ─────────────────────────────────────────────────────────

    def contexto_modo(self, modo_actual: str) -> dict:
        """Restricciones activas del modo y log del modo en curso."""
        return self._cached(
            f"modo:{modo_actual}",
            lambda: self._contexto_modo_impl(modo_actual))

    def _contexto_modo_impl(self, modo_actual: str) -> dict:
        out = {
            "modo":          modo_actual,
            "drawdown_max":  None,
            "horario_activo": False,
            "descripcion":   "",
            "restricciones": [],
        }
        try:
            cfg      = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
            modo_cfg = cfg.get("modos", {}).get(modo_actual, {})
            apex_cfg = cfg.get("apex_reglas", {})

            out["drawdown_max"]   = modo_cfg.get("drawdown_max")
            out["horario_activo"] = modo_cfg.get("horario_activo", False)
            out["descripcion"]    = modo_cfg.get("descripcion", "")

            dd = out["drawdown_max"]
            if dd is not None:
                out["restricciones"].append(f"Drawdown máx: {dd * 100:.0f}%")
            if out["horario_activo"]:
                ini = modo_cfg.get("horario_inicio", "09:30")
                fin = modo_cfg.get("horario_fin",    "14:45")
                out["restricciones"].append(f"Horario: {ini}–{fin} ET")
            if not modo_cfg.get("overnight", True):
                out["restricciones"].append("Sin posiciones overnight")
            if modo_actual == "real":
                max_dia   = modo_cfg.get("max_perdida_diaria") or apex_cfg.get("max_perdida_diaria", 1500)
                max_total = modo_cfg.get("max_perdida_total")  or apex_cfg.get("max_perdida_total",  2500)
                max_cont  = apex_cfg.get("max_contratos", 1)
                out["restricciones"].append(f"Pérdida diaria máx: ${max_dia}")
                out["restricciones"].append(f"Pérdida total máx: ${max_total}")
                out["restricciones"].append(f"Contratos máx: {max_cont}")

        except Exception as exc:
            logger.debug("contexto_modo cfg: %s", exc)

        resumen = " | ".join(out["restricciones"]) or "sin restricciones"
        logger.info("[Modo:%s] %s — %s", modo_actual, out["descripcion"], resumen)
        return out

    # ── leccion_estrategia ────────────────────────────────────────────────────

    def leccion_estrategia(self, estrategia: str) -> dict:
        """Profit factor y condiciones de operación de una estrategia."""
        return self._cached(
            f"estrategia:{estrategia}",
            lambda: self._leccion_estrategia_impl(estrategia))

    def _leccion_estrategia_impl(self, estrategia: str) -> dict:
        out = {"profit_factor": None, "cuando_funciona": "",
               "cuando_falla": ""}
        if not self.disponible:
            return out

        ruta = self._vault / "Wiki" / "estrategias-atlas.md"
        if not ruta.exists():
            return out

        try:
            texto = ruta.read_text(encoding="utf-8")
            sec = re.search(
                rf"## {re.escape(estrategia)}.*?\n(.*?)(?=\n## |\Z)",
                texto, re.DOTALL | re.IGNORECASE)
            if not sec:
                return out
            section = sec.group(1)

            pf = re.search(r"Profit Factor.*?\*\*([\d.]+)\*\*", section)
            if pf:
                out["profit_factor"] = float(pf.group(1))

            fun = re.search(
                r"### Cu[aá]ndo funciona mejor\s*\n(.*?)(?=\n###|\Z)",
                section, re.DOTALL)
            if fun:
                out["cuando_funciona"] = fun.group(1).strip()[:200]

            fal = re.search(
                r"### Cu[aá]ndo falla\s*\n(.*?)(?=\n###|\Z)",
                section, re.DOTALL)
            if fal:
                out["cuando_falla"] = fal.group(1).strip()[:200]

        except Exception as exc:
            logger.debug("ObsidianConsultor.leccion_estrategia: %s", exc)

        return out
