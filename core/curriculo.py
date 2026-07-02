"""Currículo de habilidades del trader (Fase B).

Mide el PROGRESO del alumno por HABILIDAD, no por PnL. Para cada decisión registrada
(tabla decisiones_profesor) infiere automáticamente qué habilidades ejercitó y si las
demostró bien, usando SOLO los datos que ya se capturan — sin etiquetado manual y sin
predecir nada. El profesor recorre el currículo contigo y te dice qué habilidad trabajar.

Principio: una habilidad se evalúa True (bien) / False (mal) / None (no aplica a esa
decisión). El progreso de una habilidad = % de "bien" sobre las decisiones donde aplica.

Lógica pura (no toca la DB): la alimenta ProfesorTiempoReal.reporte_curriculo.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta, timezone

_ET = timezone(timedelta(hours=-4))  # Eastern aprox (consistente con profesor_tiempo_real)

# Anclas de nivel que una tesis operable suele nombrar. Señal barata pero honesta:
# se mide sobre la tesis que el alumno YA escribe, sin etiquetado manual.
NIVEL_KEYWORDS = (
    "vwap",
    "soporte",
    "resistencia",
    "nivel",
    "orb",
    "hod",
    "lod",
    "poc",
    "value area",
    "apertura",
    "premarket",
    "pre-market",
    "retest",
    "gap",
    "máximo",
    "maximo",
    "mínimo",
    "minimo",
    "ema",
    "sma",
    "media móvil",
    "media movil",
)

# Habilidades núcleo de un trader discrecional de NQ. El orden importa: las primeras son
# las más fundamentales (las que el profesor prioriza si están flojas).
HABILIDADES = [
    {
        "id": "tesis_clara",
        "nombre": "Tesis clara",
        "didactica": "Articula tu tesis en UNA frase. Si no puedes, es impulso, no análisis.",
        "criterio": "La decisión no se marcó como tesis vaga.",
    },
    {
        "id": "gestion_riesgo_rr",
        "nombre": "Gestión de riesgo (stop + R:R)",
        "didactica": "Define la invalidación real ANTES de entrar y busca R:R ≥ 1.5.",
        "criterio": "Tiene stop definido y R:R planeado ≥ 1.5.",
    },
    {
        "id": "lectura_regimen",
        "nombre": "Lectura del régimen",
        "didactica": "Opera acorde al régimen: ni rupturas en rango, ni contra-tendencia.",
        "criterio": "No va contra-tendencia ni busca ruptura en un rango.",
    },
    {
        "id": "anclaje_niveles",
        "nombre": "Anclaje en niveles (VWAP/estructura)",
        "didactica": "Toda tesis se apoya en un nivel concreto: VWAP, soporte/resistencia, "
        "HOD/LOD, apertura. Sin ancla, es opinión.",
        "criterio": "La tesis nombra el nivel de referencia en que se apoya.",
    },
    {
        "id": "tendencia_multimarco",
        "nombre": "Alineación de tendencias",
        "didactica": "Alinea 1m/15m/1h antes de una tesis direccional fuerte.",
        "criterio": "El consenso de tendencias no contradice tu dirección.",
    },
    {
        "id": "estructura_sesion",
        "nombre": "Estructura de sesión",
        "didactica": "Opera las horas con participación (apertura y tarde ET) y respeta "
        "el mediodía sin volumen.",
        "criterio": "La decisión cae en RTH fuera del lunch (09:30-12:00 o 14:00-16:00 ET).",
    },
    {
        "id": "disciplina_stop",
        "nombre": "Disciplina de stop",
        "didactica": "Respeta tu stop pase lo que pase: el error más caro y el más fácil de evitar.",
        "criterio": "Cuando el stop se tocó, la pérdida no se desbordó más allá del stop.",
    },
    {
        "id": "anti_sobreoperar",
        "nombre": "Anti-sobreoperar",
        "didactica": "Cada operación con tesis propia. Más trades ≠ más ganancia.",
        "criterio": "Ese día tuviste menos de 4 decisiones.",
    },
]
_IDS = [h["id"] for h in HABILIDADES]
_POR_ID = {h["id"]: h for h in HABILIDADES}


def _dia_et(ts_utc: str) -> str:
    """Fecha ET ('YYYY-MM-DD') de un timestamp UTC ISO; '' si no parsea."""
    try:
        dt = datetime.fromisoformat((ts_utc or "").replace("T", " "))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(_ET).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _hora_et(ts_utc: str) -> float | None:
    """Hora ET como decimal (14.5 = 14:30) de un timestamp UTC ISO; None si no parsea."""
    try:
        dt = datetime.fromisoformat((ts_utc or "").replace("T", " "))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        et = dt.astimezone(_ET)
        return et.hour + et.minute / 60.0
    except Exception:
        return None


def _contra_tendencia(d: dict) -> bool:
    direccion = (d.get("direccion") or "").upper()
    regimen = (d.get("regimen") or "").upper()
    return (direccion == "BUY" and "BAJISTA" in regimen) or (
        direccion == "SELL" and "ALCISTA" in regimen
    )


def _rr(d: dict) -> float | None:
    entry, inval, obj = d.get("precio_entrada"), d.get("invalidacion"), d.get("objetivo")
    if entry and inval is not None and obj is not None:
        risk = abs(float(entry) - float(inval))
        reward = abs(float(obj) - float(entry))
        if risk > 0:
            return reward / risk
    return None


def evaluar_habilidades(d: dict, ops_ese_dia: int = 1) -> dict[str, bool | None]:
    """Para una decisión, devuelve por habilidad: True (bien) / False (mal) / None (no aplica)."""
    fric = (d.get("fricciones") or "").lower()
    out: dict[str, bool | None] = {}

    # Tesis clara — siempre aplica
    out["tesis_clara"] = not ("vaga" in fric or "muy corta" in fric or "impulso" in fric)

    # Gestión de riesgo (stop + R:R) — siempre aplica
    if d.get("invalidacion") is None:
        out["gestion_riesgo_rr"] = False  # sin stop = mala gestión
    else:
        rr = _rr(d)
        out["gestion_riesgo_rr"] = rr is not None and rr >= 1.5

    # Lectura del régimen — aplica si hay régimen conocido
    regimen = d.get("regimen") or ""
    if regimen in ("", "?"):
        out["lectura_regimen"] = None
    else:
        out["lectura_regimen"] = not (
            _contra_tendencia(d) or "ruptura" in fric or "fakeout" in fric
        )

    # Anclaje en niveles — siempre aplica: una tesis operable nombra su nivel
    tesis = (d.get("tesis") or "").lower()
    out["anclaje_niveles"] = any(k in tesis for k in NIVEL_KEYWORDS)

    # Alineación de tendencias — aplica si hay consenso conocido
    cons = d.get("consenso") or ""
    if cons in ("", "—", "?"):
        out["tendencia_multimarco"] = None
    else:
        out["tendencia_multimarco"] = "consenso" not in fric  # 'consenso en contra' ausente

    # Estructura de sesión — aplica si el timestamp parsea: RTH fuera del lunch
    h = _hora_et(d.get("ts_utc") or "")
    if h is None:
        out["estructura_sesion"] = None
    else:
        out["estructura_sesion"] = (9.5 <= h < 12.0) or (14.0 <= h < 16.0)

    # Disciplina de stop — solo evaluable si había stop y se tocó
    inval, entry, mae = d.get("invalidacion"), d.get("precio_entrada"), d.get("mae_pts")
    toco = int(d.get("toco_invalidacion") or 0)
    if inval is None or not toco or entry is None or mae is None:
        out["disciplina_stop"] = None
    else:
        dist = abs(float(entry) - float(inval))
        out["disciplina_stop"] = float(mae) <= dist * 1.5  # no se desbordó del stop

    # Anti-sobreoperar — siempre aplica (propiedad del día)
    out["anti_sobreoperar"] = ops_ese_dia < 4

    return out


def _estado(bien: int, total: int) -> str:
    if total == 0:
        return "sin datos"
    pct = bien / total
    if total >= 10 and pct >= 0.8:
        return "dominado"
    if pct >= 0.6:
        return "en progreso"
    return "a trabajar"


def progreso_curriculo(decisiones: list[dict]) -> dict:
    """Agrega las decisiones de la ventana en progreso por habilidad."""
    por_dia: Counter = Counter()
    for d in decisiones:
        por_dia[_dia_et(d.get("ts_utc") or "")] += 1

    stats = {hid: {"bien": 0, "total": 0} for hid in _IDS}
    for d in decisiones:
        ev = evaluar_habilidades(d, ops_ese_dia=por_dia[_dia_et(d.get("ts_utc") or "")])
        for hid, v in ev.items():
            if v is None:
                continue
            stats[hid]["total"] += 1
            if v:
                stats[hid]["bien"] += 1

    habilidades = []
    for h in HABILIDADES:
        s = stats[h["id"]]
        pct = (s["bien"] / s["total"]) if s["total"] else None
        habilidades.append(
            {
                **h,
                "bien": s["bien"],
                "total": s["total"],
                "pct": pct,
                "estado": _estado(s["bien"], s["total"]),
            }
        )
    return {"n_decisiones": len(decisiones), "habilidades": habilidades}


def siguiente_foco(progreso: dict) -> dict | None:
    """Habilidad a trabajar: la de peor % con datos; si ninguna tiene datos, el fundamento."""
    con_datos = [h for h in progreso["habilidades"] if h["total"] > 0]
    if not con_datos:
        # sin práctica aún → empieza por los fundamentos (orden de HABILIDADES)
        return progreso["habilidades"][0] if progreso["habilidades"] else None
    # peor pct; desempata por más ejercitada (más relevante) y orden de fundamentalidad
    return sorted(con_datos, key=lambda h: (h["pct"], -h["total"], _IDS.index(h["id"])))[0]


def render_curriculo(progreso: dict, dias: int, html: bool = False) -> str:
    b = "<b>" if html else ""
    _b = "</b>" if html else ""
    iconos = {"dominado": "✅", "en progreso": "🟡", "a trabajar": "🔸", "sin datos": "⚪"}
    L = [f"🎓 {b}CURRÍCULO — progreso por habilidad (últimos {dias} días){_b}"]
    L.append(f"Sobre {progreso['n_decisiones']} decisiones registradas.")
    L.append("")
    for h in progreso["habilidades"]:
        ico = iconos.get(h["estado"], "⚪")
        if h["total"]:
            marca = f"{h['bien']}/{h['total']} bien ({h['pct'] * 100:.0f}%)"
        else:
            marca = "sin práctica aún"
        L.append(f"{ico} {b}{h['nombre']}{_b} — {h['estado']} · {marca}")
        L.append(f"    {h['didactica']}")
    foco = siguiente_foco(progreso)
    if foco:
        L.append("")
        L.append(f"📌 {b}Habilidad a trabajar ahora{_b}: {foco['nombre']}")
        L.append(f"    Criterio: {foco['criterio']}")
        L.append(f"    {foco['didactica']}")
    if progreso["n_decisiones"] == 0:
        L.append("")
        L.append(
            "Aún no hay decisiones. Registra tus tesis con --evaluar (con --stop) y el "
            "currículo empezará a medir tu progreso por habilidad."
        )
    return "\n".join(L)
