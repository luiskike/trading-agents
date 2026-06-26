"""ProfesorTiempoReal — copiloto de enseñanza EN VIVO para que el usuario aprenda a operar.

A diferencia de ATLASProfesor (post-mortem: enseña DESPUÉS de cada trade), este coachea
mientras observas/operas, en tiempo real.

PRINCIPIO RECTOR (no negociable): enseña CONTEXTO y RAZONAMIENTO, nunca predice dirección.
La investigación del proyecto demostró que las señales direccionales sobre OHLCV no tienen
edge → decir "compra ahora" sería mentir con falsa confianza. El profesor te da el marco
para que TÚ decidas y, con los meses, desarrolles tu propio criterio (y tu propio edge,
que entonces validamos con el harness).

Qué hace:
  - Narra el contexto vivo (régimen, alineación de tendencias, volumen, sesión, niveles)
    con explicación didáctica — por qué importa, qué vigilaría un trader experimentado.
  - Te lanza el checklist socrático ANTES de operar (tesis, invalidación, riesgo, R:R, encaje).
  - Evalúa una operación que propones contra el contexto (sin aprobarla ni predecirla:
    señala fricciones para que pienses) y registra tu razonamiento para el post-mortem.

Reutiliza la plomería existente: agent_outputs + market_data (data.db) y send_telegram.
Entrega: consola y/o Telegram. (Dashboard = siguiente fase.) Sin dependencias nuevas.
"""

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.telegram_notifier import send_telegram  # noqa: E402
from data.db import connect  # noqa: E402

_ET = timezone(timedelta(hours=-4))  # Eastern (sin DST; suficiente para el contexto)
AGENTES = [
    "RegimeAgent",
    "TendenciaAgent",
    "VolumenAgent",
    "SessionAgent",
    "TechnicalAgent",
    "MacroAgent",
    "CorrelacionAgent",
]

# ── Diccionarios didácticos (heurísticas de enseñanza, NO predicciones) ──────────
_REGIMEN_DIDACTICA = {
    "RANGO_LATERAL": "mercado sin dirección clara. Las rupturas tienden a fallar (fakeouts); "
    "los extremos del rango suelen rechazarse. Operar rupturas aquí es de bajo %.",
    "TENDENCIA_ALCISTA_FUERTE": "momentum comprador dominante. Ir CONTRA (vender) es de bajo %; "
    "los pullbacks suelen comprarse. El riesgo es entrar tarde/extendido.",
    "TENDENCIA_BAJISTA_FUERTE": "momentum vendedor dominante. Ir CONTRA (comprar) es de bajo %; "
    "los rebotes suelen venderse. El riesgo es 'atrapar el cuchillo'.",
    "SOBREEXTENDIDO": "el precio se alejó mucho de su media. Mayor probabilidad de pausa o "
    "reversión, pero 'sobreextendido' puede estarlo más: no es señal de entrada.",
}
_DEFAULT_REGIMEN = "régimen no claro: trátalo como incertidumbre, reduce convicción y tamaño."


def _stale_min(ts_str: str) -> float:
    """Minutos de antigüedad de un timestamp ET 'YYYY-MM-DD HH:MM:SS-04:00'."""
    try:
        dt = datetime.fromisoformat(ts_str)
        return (datetime.now(_ET) - dt).total_seconds() / 60.0
    except Exception:
        return 9999.0


def _utc_a_et(ts: str) -> str:
    """Convierte un timestamp UTC ISO al formato ET de market_data ('...-04:00')."""
    try:
        dt = datetime.fromisoformat(ts.replace("T", " "))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(_ET).strftime("%Y-%m-%d %H:%M:%S-04:00")
    except Exception:
        return ts


class ProfesorTiempoReal:
    def __init__(self):
        self._ensure_schema()

    def _ensure_schema(self):
        """Tabla de decisiones del usuario (estructurada) para cerrar el learning loop."""
        try:
            with connect() as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS decisiones_profesor ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc TEXT, direccion TEXT, "
                    "tesis TEXT, precio_entrada REAL, invalidacion REAL, objetivo REAL, "
                    "regimen TEXT, consenso TEXT, fricciones TEXT, n_fricciones INTEGER, "
                    "estado TEXT DEFAULT 'abierta', mfe_pts REAL, mae_pts REAL, "
                    "toco_invalidacion INTEGER, toco_objetivo INTEGER, resultado TEXT, "
                    "veredicto_proceso TEXT, revisada_ts TEXT)"
                )
                conn.commit()
        except Exception:
            pass

    # ── lectura de estado vivo ───────────────────────────────────────────────
    def _ultima_vela(self) -> dict | None:
        with connect() as conn:
            row = conn.execute(
                "SELECT timestamp, open, high, low, close, volume FROM market_data "
                "WHERE interval='1m' ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return {
            "ts": row[0],
            "open": row[1],
            "high": row[2],
            "low": row[3],
            "close": row[4],
            "volume": row[5],
        }

    def _rango_dia(self, fecha_et: str) -> tuple[float, float]:
        with connect() as conn:
            row = conn.execute(
                "SELECT MAX(high), MIN(low) FROM market_data "
                "WHERE interval='1m' AND timestamp LIKE ?",
                (fecha_et + "%",),
            ).fetchone()
        return (float(row[0]) if row and row[0] else 0.0, float(row[1]) if row and row[1] else 0.0)

    def _agentes(self) -> dict:
        out = {}
        with connect() as conn:
            for nombre in AGENTES:
                row = conn.execute(
                    "SELECT output_json, timestamp FROM agent_outputs "
                    "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                    (nombre,),
                ).fetchone()
                if row:
                    try:
                        out[nombre] = {"data": json.loads(row[0]), "ts": row[1]}
                    except Exception:
                        out[nombre] = {"data": {}, "ts": row[1]}
        return out

    def _ops_hoy(self, fecha_iso: str) -> int:
        """Nº de operaciones del usuario hoy (para detectar sobreoperar)."""
        try:
            with connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM trades WHERE fecha_apertura LIKE ?", (fecha_iso + "%",)
                ).fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0

    # ── construcción del coaching ────────────────────────────────────────────
    def estado(self) -> dict:
        vela = self._ultima_vela()
        ahora_et = datetime.now(_ET)
        fecha_et = ahora_et.strftime("%Y-%m-%d")
        hi, lo = self._rango_dia(fecha_et)
        agentes = self._agentes()
        precio = float(vela["close"]) if vela else 0.0
        stale = _stale_min(vela["ts"]) if vela else 9999.0
        return {
            "vela": vela,
            "precio": precio,
            "stale_min": stale,
            "rango": (lo, hi),
            "agentes": agentes,
            "fecha_et": fecha_et,
            "ops_hoy": self._ops_hoy(datetime.now(UTC).strftime("%Y-%m-%d")),
        }

    def contexto_para_vision(self) -> str:
        """Resumen compacto del estado vivo de ATLAS para pasar a la visión como contexto.
        Así el profesor reconcilia lo que VE en tu pantalla con lo que los agentes calculan
        (régimen, tendencias, volumen, rango). NO es predicción — es el mismo marco didáctico."""
        e = self.estado()
        ag = e["agentes"]
        reg = ag.get("RegimeAgent", {}).get("data", {}).get("regimen", "?")
        ten = ag.get("TendenciaAgent", {}).get("data", {})
        vol = ag.get("VolumenAgent", {}).get("data", {})
        ses = ag.get("SessionAgent", {}).get("data", {})
        t1m = ten.get("tendencia_1m", "—")
        t15 = ten.get("tendencia_15m", "—")
        t1h = ten.get("tendencia_1h", "—")
        cons = ten.get("consenso", "—")
        vol_rel = float(vol.get("volumen_relativo", 0) or 0)
        momento = ses.get("momento", "?")
        lo, hi = e["rango"]
        frescura = (
            f"(⚠️ datos con {e['stale_min']:.0f} min de antigüedad — el gráfico del alumno "
            "puede ir por delante)"
            if e["stale_min"] > 5
            else "(datos en vivo)"
        )
        partes = [
            f"Estado que los agentes de ATLAS calculan AHORA {frescura}:",
            f"- Precio NQ: {e['precio']:,.2f}",
            f"- Régimen: {reg}",
            f"- Tendencias: 1m {t1m} / 15m {t15} / 1h {t1h} (consenso {cons})",
            f"- Volumen relativo: {vol_rel:.1f}× promedio",
            f"- Sesión: {momento}",
        ]
        if lo and hi:
            partes.append(f"- Rango del día: {lo:,.0f}–{hi:,.0f}")
        return "\n".join(partes)

    def coaching_actual(self, html: bool = False) -> str:
        e = self.estado()
        ag = e["agentes"]
        reg = ag.get("RegimeAgent", {}).get("data", {})
        ten = ag.get("TendenciaAgent", {}).get("data", {})
        vol = ag.get("VolumenAgent", {}).get("data", {})
        ses = ag.get("SessionAgent", {}).get("data", {})

        regimen = reg.get("regimen", "?")
        t1m = ten.get("tendencia_1m", "—")
        t15 = ten.get("tendencia_15m", "—")
        t1h = ten.get("tendencia_1h", "—")
        cons = ten.get("consenso", "—")
        vol_rel = float(vol.get("volumen_relativo", 0) or 0)
        momento = ses.get("momento", "?")
        lo, hi = e["rango"]
        b = "<b>" if html else ""
        _b = "</b>" if html else ""

        # alineación de tendencias
        tendencias = [t for t in (t1m, t15, t1h) if t not in ("—", None)]
        alineadas = len(set(tendencias)) == 1 and len(tendencias) >= 2
        if alineadas:
            nota_tend = (
                "alineadas en los 3 marcos → tendencia con momentum. Operar A FAVOR "
                "es de mayor %; contra-tendencia, de bajo %."
            )
        elif tendencias:
            nota_tend = (
                "en CONFLICTO entre marcos → indecisión. Una tesis direccional fuerte "
                "es de baja probabilidad ahora; muchos profesionales ESPERAN alineación."
            )
        else:
            nota_tend = "sin datos de tendencia claros."

        # volumen
        if vol_rel >= 1.2:
            nota_vol = f"{vol_rel:.1f}× promedio → expansión: los movimientos tienen convicción."
        elif vol_rel and vol_rel < 0.8:
            nota_vol = f"{vol_rel:.1f}× promedio → volumen flojo: rupturas poco fiables, cuidado con fakeouts."
        else:
            nota_vol = f"{vol_rel:.1f}× promedio → normal."

        nota_reg = _REGIMEN_DIDACTICA.get(regimen, _DEFAULT_REGIMEN)

        # avisos de estado
        avisos = []
        if e["stale_min"] > 5:
            avisos.append(
                f"⏸ Datos con {e['stale_min']:.0f} min de antigüedad (¿mercado cerrado/pausa?). "
                "Te muestro el último estado conocido."
            )
        if e["ops_hoy"] >= 4:
            avisos.append(
                f"⚠️ Ya hay {e['ops_hoy']} operaciones hoy. Cuidado con SOBREOPERAR: "
                "más trades ≠ más ganancia. ¿Cada una tuvo tesis propia o es impulso?"
            )

        # "qué vigilar" según contexto
        vigilar = []
        if regimen == "RANGO_LATERAL" and lo and hi:
            vigilar.append(
                f"Estás en rango {lo:,.0f}–{hi:,.0f}. Vigila cómo reacciona el precio en los "
                "extremos (¿rechazo o ruptura con volumen?). Las rupturas sin volumen suelen fallar."
            )
        if not alineadas and tendencias:
            vigilar.append(
                "Tendencias en conflicto: pregúntate si tu tesis depende de un marco que el "
                "otro contradice. Si sí, tu invalidación está cerca."
            )
        if "ALCISTA" in regimen:
            vigilar.append(
                "En tendencia alcista, los PULLBACKS a soporte/medias son donde el % juega a favor "
                "del largo — no las extensiones verticales (entras tarde)."
            )
        if "BAJISTA" in regimen:
            vigilar.append(
                "En tendencia bajista, los REBOTES a resistencia son donde el % juega a favor del "
                "corto — comprar el rebote es 'atrapar el cuchillo'."
            )
        if not vigilar:
            vigilar.append(
                "Sin un setup claro de libro. La mejor operación a veces es NO operar y esperar "
                "una situación que entiendas bien."
            )

        L = []
        L.append(f"🎓 {b}PROFESOR ATLAS — en vivo{_b} ({datetime.now(UTC).strftime('%H:%M')} UTC)")
        L.append(
            f"NQ: {e['precio']:,.2f}" + (f"  | rango día: {lo:,.0f}–{hi:,.0f}" if lo and hi else "")
        )
        for a in avisos:
            L.append(a)
        L.append("")
        L.append(f"📊 {b}Contexto{_b} (esto NO es una predicción):")
        L.append(f"• Régimen: {b}{regimen}{_b} — {nota_reg}")
        L.append(f"• Tendencias: 1m {t1m} / 15m {t15} / 1h {t1h} (consenso {cons}) → {nota_tend}")
        L.append(f"• Volumen: {nota_vol}")
        L.append(f"• Sesión: {momento}")
        L.append("")
        L.append(f"👁 {b}Qué vigilar ahora{_b}:")
        for v in vigilar:
            L.append(f"• {v}")
        L.append("")
        L.append(f"🧭 {b}Antes de operar, respóndete{_b}:")
        L.append("1. ¿Cuál es tu tesis, en UNA frase? (si no puedes, no operes)")
        L.append("2. ¿Dónde está tu invalidación (stop) y POR QUÉ ahí?")
        L.append("3. ¿Cuánto arriesgas en $ y cuál es tu R:R? (busca ≥ 1.5)")
        L.append(
            "4. ¿Encajas con el régimen, o vas en contra? Si en contra, ¿por qué crees que esta vez sí?"
        )
        L.append("")
        L.append(
            "⚠️ Nadie predice el próximo tick. Esto es contexto para TU decisión, no una señal."
        )
        return "\n".join(L)

    def evaluar_propuesta(
        self,
        direccion: str,
        tesis: str,
        invalidacion: float | None = None,
        objetivo: float | None = None,
        html: bool = False,
    ) -> str:
        """Evalúa una operación que propones — señala FRICCIONES con el contexto para que
        pienses. NO la aprueba ni predice. Persiste la decisión (con su contexto, tesis e
        invalidación) para revisarla luego contra el mercado real (learning loop)."""
        e = self.estado()
        ag = e["agentes"]
        reg = ag.get("RegimeAgent", {}).get("data", {})
        ten = ag.get("TendenciaAgent", {}).get("data", {})
        regimen = reg.get("regimen", "?")
        cons = ten.get("consenso", "—")
        direccion = direccion.upper()
        precio = e["precio"]
        b = "<b>" if html else ""
        _b = "</b>" if html else ""

        fricciones = []
        if direccion == "BUY" and "BAJISTA" in regimen:
            fricciones.append(
                f"Vas LARGO en régimen {regimen} (tendencia bajista). Es contra-tendencia: "
                "el % histórico no te acompaña. ¿Tu tesis lo justifica explícitamente?"
            )
        if direccion == "SELL" and "ALCISTA" in regimen:
            fricciones.append(
                f"Vas CORTO en régimen {regimen} (tendencia alcista). Es contra-tendencia. "
                "¿Qué ves que el momentum no?"
            )
        # fricciones tesis-vs-régimen por palabras clave
        tl = (tesis or "").lower()
        if regimen == "RANGO_LATERAL" and any(
            p in tl for p in ("romp", "ruptura", "breakout", "quiebr")
        ):
            fricciones.append(
                "Tu tesis es de RUPTURA, pero el régimen es RANGO_LATERAL: ahí las rupturas "
                "fallan a menudo (fakeouts). ¿Tienes confirmación real (volumen, retest) o "
                "estás comprando el primer pico? Define cómo sabrás si es trampa."
            )
        if "SOBREEXTENDIDO" in regimen and any(
            p in tl for p in ("sigue", "continua", "momentum", "más", "mas")
        ):
            fricciones.append(
                "Buscas continuación con el precio ya SOBREEXTENDIDO: el riesgo/recompensa "
                "empeora cuanto más lejos de la media. ¿Tu entrada está en pullback o en extensión?"
            )
        if isinstance(cons, str) and cons not in ("—", ""):
            if (direccion == "BUY" and "BAJ" in cons.upper()) or (
                direccion == "SELL" and "ALC" in cons.upper()
            ):
                fricciones.append(
                    f"El consenso de tendencias ({cons}) contradice tu dirección {direccion}."
                )
        if len((tesis or "").strip()) < 15:
            fricciones.append(
                "Tu tesis es muy corta/vaga. Si no la puedes articular con claridad, "
                "probablemente es impulso, no análisis."
            )
        if e["ops_hoy"] >= 4:
            fricciones.append(
                f"Llevas {e['ops_hoy']} ops hoy — revisa si esto es disciplina o revancha."
            )

        fricciones_txt = " | ".join(fricciones) if fricciones else ""
        dec_id = self._persistir_decision(
            direccion,
            tesis,
            precio,
            invalidacion,
            objetivo,
            regimen,
            cons,
            fricciones_txt,
            len(fricciones),
        )

        inval_str = f"{invalidacion:,.2f}" if invalidacion else "— (no definida)"
        obj_str = f"{objetivo:,.2f}" if objetivo else "—"
        L = [
            f"🧪 {b}Evaluación de tu propuesta #{dec_id}{_b}: {direccion} @ {precio:,.2f}",
            f'Tesis registrada: "{tesis}"',
            f"Invalidación (stop): {inval_str} | Objetivo: {obj_str}",
            f"Contexto: régimen {regimen}, consenso tendencias {cons}",
            "",
        ]
        if not invalidacion:
            L.append(
                "❗ No definiste invalidación. Primera lección: SIN stop no hay plan, hay esperanza. "
                "Pásalo con --stop para que pueda revisar tu decisión contra el mercado."
            )
            L.append("")
        if fricciones:
            L.append(f"⚠️ {b}Fricciones a pensar{_b} (no es un 'no', es para que afines):")
            for f in fricciones:
                L.append(f"• {f}")
        else:
            L.append(
                "✅ No detecto fricciones obvias con el contexto. Eso NO significa que ganará — "
                "significa que tu plan es coherente con la situación. El resultado dependerá del mercado."
            )
        L.append("")
        L.append(
            f"Recordatorio: respeta tu stop pase lo que pase. Tu trabajo es ejecutar bien el plan, "
            f"no acertar el resultado. Revisaremos la decisión #{dec_id} contra el mercado real."
        )
        return "\n".join(L)

    def _persistir_decision(
        self,
        direccion,
        tesis,
        precio,
        invalidacion,
        objetivo,
        regimen,
        consenso,
        fricciones_txt,
        n_fric,
    ) -> int:
        dec_id = -1
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
        try:
            with connect() as conn:
                cur = conn.execute(
                    "INSERT INTO decisiones_profesor (ts_utc, direccion, tesis, precio_entrada, "
                    "invalidacion, objetivo, regimen, consenso, fricciones, n_fricciones, estado) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,'abierta')",
                    (
                        ts,
                        direccion,
                        tesis,
                        precio,
                        invalidacion,
                        objetivo,
                        regimen,
                        consenso,
                        fricciones_txt,
                        n_fric,
                    ),
                )
                conn.commit()
                dec_id = cur.lastrowid
        except Exception:
            pass
        # espejo humano en el vault
        try:
            ruta = Path(r"C:\ATLAS-Knowledge") / "Profesor" / "diario-decisiones.md"
            ruta.parent.mkdir(parents=True, exist_ok=True)
            if not ruta.exists():
                ruta.write_text(
                    "# Diario de decisiones (profesor en vivo)\n\n"
                    "| # | Fecha UTC | Dir | @ | Stop | Régimen | Consenso | Tesis |\n"
                    "|---|---|---|---|---|---|---|---|\n",
                    encoding="utf-8",
                )
            inval_s = f"{invalidacion:,.2f}" if invalidacion else "—"
            fila = (
                f"| {dec_id} | {datetime.now(UTC).strftime('%Y-%m-%d %H:%M')} | {direccion} "
                f"| {precio:,.2f} | {inval_s} | {regimen} | {consenso} | {tesis} |\n"
            )
            with ruta.open("a", encoding="utf-8") as f:
                f.write(fila)
        except Exception:
            pass
        return dec_id

    # ── learning loop: revisar decisiones contra el mercado real ─────────────
    def _candles_desde(self, ts_et: str, ventana_horas: int):
        with connect() as conn:
            return conn.execute(
                "SELECT timestamp, high, low, close FROM market_data "
                "WHERE interval='1m' AND timestamp >= ? ORDER BY timestamp ASC LIMIT ?",
                (ts_et, ventana_horas * 60),
            ).fetchall()

    def _revisar_una(self, row: dict, ventana_horas: int) -> str | None:
        entry = float(row["precio_entrada"] or 0)
        direccion = row["direccion"]
        inval = row["invalidacion"]
        obj = row["objetivo"]
        ts_et = _utc_a_et(row["ts_utc"])
        candles = self._candles_desde(ts_et, ventana_horas)
        if len(candles) < 5:
            return None  # sin suficiente mercado posterior aún → dejar 'abierta'

        mfe = mae = 0.0
        toco_inval = toco_obj = False
        resol = None
        for _, hi, lo, _cl in candles:
            hi, lo = float(hi), float(lo)
            if direccion == "BUY":
                fav, adv = hi - entry, entry - lo
                hit_inval = (inval is not None) and lo <= inval
                hit_obj = (obj is not None) and hi >= obj
            else:
                fav, adv = entry - lo, hi - entry
                hit_inval = (inval is not None) and hi >= inval
                hit_obj = (obj is not None) and lo <= obj
            mfe = max(mfe, fav)
            mae = max(mae, adv)
            if hit_inval:  # conservador: si ambos en la vela, gana la invalidación
                toco_inval = True
                resol = "invalidacion"
                break
            if hit_obj:
                toco_obj = True
                resol = "objetivo"
                break

        ult_close = float(candles[-1][3])
        net = (ult_close - entry) if direccion == "BUY" else (entry - ult_close)
        if resol == "objetivo":
            resultado, favorable = "objetivo alcanzado", True
        elif resol == "invalidacion":
            resultado, favorable = "invalidación tocada", False
        else:
            resultado, favorable = (
                f"sin resolver en {ventana_horas}h (neto {net:+.1f} pts)",
                net > 0,
            )

        had_fric = int(row["n_fricciones"] or 0) > 0
        if favorable and not had_fric:
            ver = (
                "PROCESO SÓLIDO ✅ — plan coherente con el contexto y resultado a favor. "
                "Esto es lo repetible. Identifica QUÉ leíste bien para reconocerlo de nuevo."
            )
        elif favorable and had_fric:
            ver = (
                "Salió a favor PESE a las fricciones que señalé ⚠️ — cuidado: no confundas suerte "
                "con proceso. El riesgo era alto; si repites este patrón, el % no te acompaña. "
                f"Fricción que ignoraste: {row['fricciones']}"
            )
        elif (not favorable) and not had_fric:
            ver = (
                "Pérdida de BUEN proceso 🟦 — el plan era coherente y el mercado fue en contra. "
                "Es normal y esperable. La pregunta clave: ¿respetaste tu stop? Si sí, hiciste TODO "
                "bien; una pérdida así no es un error."
            )
        else:
            ver = (
                "Pérdida + las fricciones que señalé se MATERIALIZARON 🟥 — aquí sí hay lección real. "
                f"Lo que avisé: {row['fricciones']}. Próxima vez, exígete resolver esa fricción "
                "ANTES de entrar (confirmación, retest, esperar alineación)."
            )

        disc = ""
        if inval is not None and toco_inval and mae > abs(entry - float(inval)) * 1.5:
            disc = (
                f"\n⚠️ El precio fue {mae:.0f} pts en contra (tu stop estaba a "
                f"{abs(entry - float(inval)):.0f}). Si tu pérdida real fue mayor, NO respetaste el stop "
                "— ese es el error más caro y el más fácil de corregir."
            )

        try:
            with connect() as conn:
                conn.execute(
                    "UPDATE decisiones_profesor SET estado='revisada', mfe_pts=?, mae_pts=?, "
                    "toco_invalidacion=?, toco_objetivo=?, resultado=?, veredicto_proceso=?, "
                    "revisada_ts=? WHERE id=?",
                    (
                        round(mfe, 1),
                        round(mae, 1),
                        int(toco_inval),
                        int(toco_obj),
                        resultado,
                        ver,
                        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
                        row["id"],
                    ),
                )
                conn.commit()
        except Exception:
            pass

        return (
            f"🔁 Revisión decisión #{row['id']} — {direccion} @ {entry:,.2f}\n"
            f'Tu tesis: "{row["tesis"]}"\n'
            f"Resultado: {resultado} | MFE +{mfe:.0f} pts / MAE -{mae:.0f} pts\n"
            f"📚 Lección: {ver}{disc}"
        )

    def revisar_decisiones(self, ventana_horas: int = 6, min_edad_horas: float = 2.0) -> list[str]:
        corte = (datetime.now(UTC) - timedelta(hours=min_edad_horas)).strftime("%Y-%m-%dT%H:%M:%S")
        try:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT id, ts_utc, direccion, tesis, precio_entrada, invalidacion, objetivo, "
                    "regimen, consenso, fricciones, n_fricciones FROM decisiones_profesor "
                    "WHERE estado='abierta' AND ts_utc <= ? ORDER BY id ASC",
                    (corte,),
                ).fetchall()
        except Exception:
            return []
        cols = [
            "id",
            "ts_utc",
            "direccion",
            "tesis",
            "precio_entrada",
            "invalidacion",
            "objetivo",
            "regimen",
            "consenso",
            "fricciones",
            "n_fricciones",
        ]
        reviews = []
        for r in rows:
            d = dict(zip(cols, r, strict=True))
            txt = self._revisar_una(d, ventana_horas)
            if txt:
                reviews.append(txt)
        return reviews

    # ── push automático en vivo ──────────────────────────────────────────────
    def correr_loop(self, intervalo_min: int = 15, check_seg: int = 60, stale_max: float = 12.0):
        """Empuja coaching a Telegram en cambios de régimen y cada `intervalo_min`;
        además revisa decisiones maduras y manda sus lecciones. Pensado para correr
        en segundo plano durante la sesión. No empuja con datos stale (mercado cerrado)."""
        import time

        print(
            f"[Profesor loop] iniciado — intervalo {intervalo_min}min, check {check_seg}s. "
            "Ctrl+C para detener."
        )
        last_regimen = None
        last_consenso = None
        last_push = 0.0
        while True:
            try:
                e = self.estado()
                ag = e["agentes"]
                reg = ag.get("RegimeAgent", {}).get("data", {}).get("regimen", "?")
                cons = ag.get("TendenciaAgent", {}).get("data", {}).get("consenso", "?")
                ahora = time.time()
                if e["stale_min"] <= stale_max:
                    cambio_reg = last_regimen is not None and reg != last_regimen
                    cambio_tend = last_consenso is not None and cons != last_consenso
                    if cambio_reg or cambio_tend or (ahora - last_push >= intervalo_min * 60):
                        if cambio_reg:
                            extra = f"🔔 <b>Cambio de régimen:</b> {last_regimen} → {reg}\n\n"
                        elif cambio_tend:
                            extra = f"🔔 <b>Cambio de tendencia:</b> {last_consenso} → {cons}\n\n"
                        else:
                            extra = ""
                        if send_telegram(extra + self.coaching_actual(html=True)):
                            motivo = (
                                "cambio régimen"
                                if cambio_reg
                                else "cambio tendencia"
                                if cambio_tend
                                else "intervalo"
                            )
                            print(f"[Profesor loop] coaching enviado ({reg} — {motivo})")
                        last_push = ahora
                    last_regimen = reg
                    last_consenso = cons
                # lecciones del learning loop (decisiones que ya maduraron)
                for txt in self.revisar_decisiones():
                    send_telegram(txt.replace("📚", "<b>📚</b>"))
                    print("[Profesor loop] lección enviada")
            except KeyboardInterrupt:
                print("[Profesor loop] detenido.")
                break
            except Exception as exc:
                print(f"[Profesor loop] error: {exc}")
            time.sleep(check_seg)


def main():
    p = argparse.ArgumentParser(description="Profesor ATLAS en tiempo real")
    p.add_argument("--telegram", action="store_true", help="enviar a Telegram")
    p.add_argument(
        "--evaluar",
        nargs=2,
        metavar=("DIR", "TESIS"),
        help='evaluar una propuesta: --evaluar BUY "rompe el rango con volumen"',
    )
    p.add_argument("--stop", type=float, default=None, help="nivel de invalidación (stop)")
    p.add_argument("--target", type=float, default=None, help="objetivo (opcional)")
    p.add_argument(
        "--revisar",
        action="store_true",
        help="revisar decisiones pasadas contra el mercado real (learning loop)",
    )
    p.add_argument(
        "--min-horas",
        type=float,
        default=2.0,
        help="antigüedad mínima (h) para revisar una decisión (default 2)",
    )
    p.add_argument("--ventana", type=int, default=6, help="ventana (h) a mirar tras la decisión")
    p.add_argument("--loop", action="store_true", help="modo push: coaching automático a Telegram")
    p.add_argument(
        "--intervalo", type=int, default=15, help="minutos entre push en --loop (default 15)"
    )
    args = p.parse_args()
    prof = ProfesorTiempoReal()

    if args.loop:
        prof.correr_loop(intervalo_min=args.intervalo)
        return

    if args.revisar:
        reviews = prof.revisar_decisiones(ventana_horas=args.ventana, min_edad_horas=args.min_horas)
        if not reviews:
            print("No hay decisiones listas para revisar (necesitan mercado posterior suficiente).")
        for txt in reviews:
            print("\n" + txt)
            if args.telegram:
                send_telegram(txt.replace("📚", "<b>📚</b>"))
        return

    if args.evaluar:
        consola = prof.evaluar_propuesta(
            args.evaluar[0],
            args.evaluar[1],
            invalidacion=args.stop,
            objetivo=args.target,
            html=False,
        )
        print(consola)
        if args.telegram:
            send_telegram(
                prof.evaluar_propuesta(
                    args.evaluar[0],
                    args.evaluar[1],
                    invalidacion=args.stop,
                    objetivo=args.target,
                    html=True,
                )
            )
        return

    print(prof.coaching_actual(html=False))
    if args.telegram:
        ok = send_telegram(prof.coaching_actual(html=True))
        print("\n[Telegram enviado]" if ok else "\n[Telegram no configurado/falló]")


if __name__ == "__main__":
    main()
