import sys
import json
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytz
import requests
from agents.base import AgentBase
from data.db import connect
from data.yfinance_loader import yf_download_seguro

log = logging.getLogger("MacroAgent")

EASTERN  = pytz.timezone("America/New_York")
COLOMBIA = pytz.timezone("America/Bogota")

FF_URL   = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TIMEOUT  = 8  # segundos

# Palabras clave de eventos que afectan el NQ
NQ_KEYWORDS = [
    "fed interest rate", "fomc", "non-farm payroll", "nfarm", "nfp",
    "cpi", "consumer price", "gdp", "gross domestic",
    "ism manufacturing", "ism services", "ism non-manufacturing",
    "jobless claims", "initial claims",
    "pce", "retail sales", "unemployment",
]

BLOQUEO_ANTES_MIN  = 20   # bloquear N min antes del evento
BLOQUEO_DESPUES_MIN = 15  # bloquear N min después del evento


def _es_evento_nq(nombre: str) -> bool:
    nombre_l = nombre.lower()
    return any(kw in nombre_l for kw in NQ_KEYWORDS)


def _parse_hora_et(fecha_str: str, hora_str: str) -> datetime | None:
    """Convierte strings de ForexFactory a datetime con tz ET."""
    try:
        # fecha_str: "05-27-2026", hora_str: "8:30am" o "All Day"
        if not hora_str or "all day" in hora_str.lower():
            return None
        dt_str = f"{fecha_str} {hora_str}"
        dt_naive = datetime.strptime(dt_str, "%m-%d-%Y %I:%M%p")
        return EASTERN.localize(dt_naive)
    except Exception:
        return None


class MacroAgent(AgentBase):
    _VIX_TTL = 300  # refrescar VIX cada 5 min — evitar descarga en cada ciclo de 60s

    def __init__(self):
        super().__init__("MacroAgent")
        self._cache: list = []
        self._cache_ts: datetime | None = None
        self._vix_actual:  float          = 0.0
        self._vix_cambio:  float          = 0.0
        self._vix_cache_ts: datetime | None = None

    # ── Descargar y guardar calendario ───────────────────────────────────────

    def fetch_calendar(self) -> list:
        """Descarga el calendario de ForexFactory y guarda en SQLite."""
        try:
            resp = requests.get(FF_URL, timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            log.warning(f"fetch_calendar falló: {exc}. Usando caché local.")
            return self._cargar_cache_local()

        eventos_nq = []
        with connect() as conn:
            for ev in data:
                nombre  = ev.get("title", "")
                impacto = ev.get("impact", "").lower()
                fecha   = ev.get("date", "")
                hora    = ev.get("time", "")

                if impacto not in ("high", "medium"):
                    continue
                if not _es_evento_nq(nombre):
                    continue

                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO macro_events "
                        "(fecha, hora_et, nombre, impacto) VALUES (?, ?, ?, ?)",
                        (fecha, hora, nombre, impacto)
                    )
                except Exception:
                    pass

                dt_et = _parse_hora_et(fecha, hora)
                eventos_nq.append({
                    "nombre": nombre,
                    "fecha":  fecha,
                    "hora_et": hora,
                    "impacto": impacto,
                    "dt_et":   dt_et,
                })

        self._cache    = eventos_nq
        self._cache_ts = datetime.now(timezone.utc)
        log.info(f"fetch_calendar: {len(eventos_nq)} eventos NQ de la semana.")
        return eventos_nq

    def _cargar_cache_local(self) -> list:
        """Lee eventos de la semana actual desde SQLite."""
        hoy     = datetime.now(EASTERN)
        lunes   = (hoy - timedelta(days=hoy.weekday())).strftime("%m-%d-%Y")
        viernes = (hoy + timedelta(days=4 - hoy.weekday())).strftime("%m-%d-%Y")
        with connect() as conn:
            rows = conn.execute(
                "SELECT fecha, hora_et, nombre, impacto FROM macro_events "
                "WHERE fecha >= ? AND fecha <= ? ORDER BY fecha, hora_et",
                (lunes, viernes)
            ).fetchall()
        return [
            {"nombre": r[2], "fecha": r[0], "hora_et": r[1], "impacto": r[3],
             "dt_et": _parse_hora_et(r[0], r[1])}
            for r in rows
        ]

    def get_weekly_events(self) -> list:
        if not self._cache:
            self._cache = self._cargar_cache_local()
        return self._cache

    # ── Verificar eventos próximos ────────────────────────────────────────────

    def check_upcoming_events(self, df=None) -> dict:
        """Retorna si hay evento próximo y si se debe bloquear la operación."""
        ahora_et = datetime.now(EASTERN)
        eventos  = self.get_weekly_events()

        proximo  = None
        bloquear = False

        for ev in eventos:
            dt_et = ev.get("dt_et")
            if dt_et is None:
                continue
            diff_min = (dt_et - ahora_et).total_seconds() / 60

            # Antes del evento
            if 0 < diff_min <= BLOQUEO_ANTES_MIN:
                if proximo is None or diff_min < (proximo.get("minutos_para_evento", 999)):
                    dt_col = dt_et.astimezone(COLOMBIA)
                    proximo = {
                        "nombre":              ev["nombre"],
                        "hora_ny":             dt_et.strftime("%I:%M %p ET"),
                        "hora_colombia":       dt_col.strftime("%I:%M %p"),
                        "impacto":             ev["impacto"],
                        "minutos_para_evento": int(diff_min),
                    }
                bloquear = True

            # Después del evento (bloqueo de decaimiento)
            elif -BLOQUEO_DESPUES_MIN <= diff_min <= 0:
                bloquear = True
                if proximo is None:
                    dt_col = dt_et.astimezone(COLOMBIA)
                    proximo = {
                        "nombre":              ev["nombre"],
                        "hora_ny":             dt_et.strftime("%I:%M %p ET"),
                        "hora_colombia":       dt_col.strftime("%I:%M %p"),
                        "impacto":             ev["impacto"],
                        "minutos_para_evento": int(diff_min),
                    }

        # Próximo evento de la semana (informativo, aunque no bloquee)
        proximo_semana = None
        _FAR_FUTURE = datetime(2099, 1, 1, tzinfo=EASTERN)
        for ev in sorted(eventos, key=lambda e: e.get("dt_et") or _FAR_FUTURE):
            dt_et = ev.get("dt_et")
            if dt_et and dt_et > ahora_et:
                dt_col = dt_et.astimezone(COLOMBIA)
                proximo_semana = {
                    "nombre":        ev["nombre"],
                    "hora_ny":       dt_et.strftime("%I:%M %p ET"),
                    "hora_colombia": dt_col.strftime("%I:%M %p"),
                    "impacto":       ev["impacto"],
                }
                break

        if bloquear and proximo:
            mins = proximo["minutos_para_evento"]
            if mins > 0:
                razon = f"{proximo['nombre']} en {mins} min. No operar."
            else:
                razon = f"{proximo['nombre']} ocurrió hace {abs(mins)} min. Esperando estabilización."
        else:
            razon = ""

        return {
            "operar":          not bloquear,
            "razon":           razon,
            "proximo_evento":  proximo,
            "proximo_semana":  proximo_semana,
            "eventos_semana":  [
                {"nombre": e["nombre"], "hora_ny": e["hora_et"], "impacto": e["impacto"]}
                for e in eventos
            ],
        }

    # ── analizar ─────────────────────────────────────────────────────────────

    def analizar(self, df=None) -> dict:
        # Refrescar caché cada 6 horas
        necesita_refresh = (
            self._cache_ts is None or
            (datetime.now(timezone.utc) - self._cache_ts).total_seconds() > 6 * 3600
        )
        if necesita_refresh:
            try:
                self.fetch_calendar()
            except Exception as exc:
                log.warning(f"analizar: fetch_calendar falló: {exc}")

        resultado = self.check_upcoming_events(df)
        pev = resultado.get("proximo_evento")
        psem = resultado.get("proximo_semana")

        # VIX — caché de 5 min + timeout de 10s para no bloquear el scheduler
        vix_actual    = self._vix_actual
        vix_cambio    = self._vix_cambio
        alerta_vix    = False
        no_operar_vix = False
        _vix_necesita_refresh = (
            self._vix_cache_ts is None or
            (datetime.now(timezone.utc) - self._vix_cache_ts).total_seconds() > self._VIX_TTL
        )
        if _vix_necesita_refresh:
            try:
                _vix = yf_download_seguro(
                    "^VIX", timeout=10,
                    period="1d", interval="1m",
                    progress=False, auto_adjust=True,
                )
                if _vix is not None and not _vix.empty:
                    if hasattr(_vix.columns, "nlevels") and _vix.columns.nlevels > 1:
                        _vix.columns = _vix.columns.get_level_values(0)
                    _vc = _vix["Close"].dropna()
                    if len(_vc) > 0:
                        vix_actual = round(float(_vc.iloc[-1]), 2)
                        if len(_vc) >= 60:
                            vix_cambio = round(vix_actual - float(_vc.iloc[-60]), 2)
                        self._vix_actual   = vix_actual
                        self._vix_cambio   = vix_cambio
                        self._vix_cache_ts = datetime.now(timezone.utc)
                        if vix_actual > 25:
                            log.warning("VIX alto: %.1f — bloqueando operaciones.", vix_actual)
                        elif vix_cambio > 2.0:
                            log.info("Alerta VIX: +%.1f pts en la última hora.", vix_cambio)
            except Exception as _exc:
                log.debug("VIX download falló: %s", _exc)
        no_operar_vix = vix_actual > 25
        alerta_vix    = vix_cambio > 2.0

        if not resultado["operar"] and pev:
            mins = pev["minutos_para_evento"]
            if mins > 0:
                explicacion = (
                    f"⚠️ {pev['nombre']} en {mins} minutos ({pev['hora_ny']}). "
                    f"Los datos pueden mover el NQ cientos de puntos en segundos. "
                    f"Mejor esperar {BLOQUEO_DESPUES_MIN} min después del dato."
                )
            else:
                explicacion = (
                    f"⚠️ {pev['nombre']} ocurrió hace {abs(mins)} min. "
                    f"Esperando que la volatilidad se estabilice."
                )
        elif psem:
            explicacion = (
                f"✅ Sin eventos en los próximos {BLOQUEO_ANTES_MIN} min. "
                f"Próximo evento relevante: {psem['nombre']} a las {psem['hora_ny']}."
            )
        else:
            explicacion = f"✅ Sin eventos de alto impacto para el NQ esta semana."

        operar_final = resultado["operar"] and not no_operar_vix
        razon_final  = resultado["razon"]
        if no_operar_vix:
            razon_vix  = f"VIX alto: {vix_actual:.1f} (umbral >25)."
            explicacion = f"⚠️ {razon_vix} {explicacion}"
            if not resultado["razon"]:  # eventos OK pero VIX bloquea
                razon_final = razon_vix
        elif alerta_vix:
            explicacion += f" ⚠️ Alerta VIX: subió +{vix_cambio:.1f} pts en la última hora."

        output = {
            "operar":         operar_final,
            "razon":          razon_final,
            "proximo_evento": pev,
            "proximo_semana": psem,
            "eventos_semana": resultado["eventos_semana"],
            "explicacion":    explicacion,
            "vix_actual":     vix_actual,
            "vix_cambio":     vix_cambio,
            "alerta_vix":     alerta_vix,
        }
        confianza = 1.0 if operar_final else 0.0
        self.guardar_output(output, confianza)
        return output


if __name__ == "__main__":
    from data.db import crear_tablas
    crear_tablas()
    agente = MacroAgent()
    out = agente.analizar()
    print("Operar:", out["operar"])
    print("Explicación:", out["explicacion"])
    print("Eventos semana:", len(out["eventos_semana"]))
    if out["proximo_semana"]:
        print("Próximo:", out["proximo_semana"]["nombre"], out["proximo_semana"]["hora_ny"])
