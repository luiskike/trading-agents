"""ProfesorWeb — Hito 1: el Profesor en el navegador, en tiempo real.

Sirve una página con el gráfico de velas de NQ y un panel donde el Profesor
opina en vivo (contexto didáctico) y PROPONE entradas cuando detecta un setup
de libro (ruptura ORB, pullback al VWAP) — siempre con niveles completos
(entrada/stop/objetivo), sus fricciones y las estadísticas históricas HONESTAS
del setup (ninguno tiene edge validado por el harness; se dice tal cual).

Clave de diseño: NO lee la pantalla del usuario. El gráfico y el Profesor
beben de la MISMA fuente (market_data del motor), así que están sincronizados
por construcción. El delay del feed (paper IB diferido ~10-15 min) se muestra
en la UI en vez de ocultarse.

Cada propuesta se persiste en decisiones_profesor (autor='profesor') para que
el learning loop existente (revisar_decisiones) la califique después contra el
mercado real — el Profesor también rinde cuentas.

Sin dependencias nuevas: starlette + uvicorn + websockets ya estaban en venv.

Uso:  venv\\Scripts\\python.exe web\\profesor_web.py  [--port 8765]
"""

import argparse
import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import socket
import sys
import time
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent.parent))

import uvicorn  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import FileResponse, JSONResponse  # noqa: E402
from starlette.routing import Route, WebSocketRoute  # noqa: E402
from starlette.websockets import WebSocket  # noqa: E402

from core import escuela  # noqa: E402
from core.obsidian_consultor import ObsidianConsultor  # noqa: E402
from core.profesor_tiempo_real import ProfesorTiempoReal, calcular_fricciones  # noqa: E402
from data.db import (  # noqa: E402
    connect,
    obtener_lesson_reciente,
    obtener_trader_profile,
)

_ET = ZoneInfo("America/New_York")
_STATIC = Path(__file__).parent / "static"

# ── autenticación multi-usuario (Hitos 3-4) ─────────────────────────────────
# PROFESOR_WEB_CLAVE en .env = clave del DUEÑO (usuario_id 0) y a la vez el
# secreto que firma las sesiones. Sin ella la app SOLO acepta localhost (dueño).
# Con ella: el dueño entra con la clave maestra; los ALUMNOS se registran con
# nombre+contraseña (usuario_id ≥ 1) y ven únicamente SUS decisiones y progreso.
# La sesión es una cookie firmada HMAC "uid.exp.firma" de 30 días.

_ENV_PATH = Path(os.environ.get("ATLAS_HOME") or Path(__file__).parent.parent) / ".env"
_COOKIE = "profesor_sesion"
_SESION_DIAS = 30
_LOOPBACK = ("127.0.0.1", "::1", "localhost", "")
_RUTAS_LIBRES = ("/", "/api/login", "/api/registro")


def _leer_env(clave: str) -> str:
    try:
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(clave):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


CLAVE = os.environ.get("PROFESOR_WEB_CLAVE") or _leer_env("PROFESOR_WEB_CLAVE")
_REGISTRO_ABIERTO = (
    os.environ.get("PROFESOR_WEB_REGISTRO") or _leer_env("PROFESOR_WEB_REGISTRO") or "1"
).lower() in ("1", "true", "si", "sí", "yes")
_INTENTOS: dict[str, list[float]] = {}  # ip -> timestamps de intentos fallidos


# — tabla de usuarios (alumnos); el dueño es el uid 0 virtual, no vive en la tabla —
def _asegurar_usuarios():
    with connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS usuarios ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT UNIQUE NOT NULL, "
            "clave_hash TEXT NOT NULL, salt TEXT NOT NULL, creado TEXT NOT NULL, "
            "ultimo_acceso TEXT)"
        )
        conn.commit()


def _hash_clave(clave: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(salt), 200_000).hex()


def _crear_usuario(nombre: str, clave: str) -> tuple[int | None, str]:
    nombre = nombre.strip()
    if not (3 <= len(nombre) <= 40):
        return None, "El nombre debe tener entre 3 y 40 caracteres."
    if len(clave) < 6:
        return None, "La contraseña debe tener al menos 6 caracteres."
    salt = os.urandom(16).hex()
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO usuarios (nombre, clave_hash, salt, creado) VALUES (?,?,?,?)",
                (nombre, _hash_clave(clave, salt), salt, datetime.now(UTC).isoformat()),
            )
            conn.commit()
            return cur.lastrowid, "ok"
    except Exception:
        return None, "Ese nombre ya está en uso."


def _verificar_usuario(nombre: str, clave: str) -> int | None:
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT id, clave_hash, salt FROM usuarios WHERE nombre=?", (nombre.strip(),)
            ).fetchone()
            if not row:
                return None
            if hmac.compare_digest(row[1], _hash_clave(clave, row[2])):
                conn.execute(
                    "UPDATE usuarios SET ultimo_acceso=? WHERE id=?",
                    (datetime.now(UTC).isoformat(), row[0]),
                )
                conn.commit()
                return int(row[0])
    except Exception:
        pass
    return None


def _nombre_usuario(uid: int) -> str:
    if uid == 0:
        return "(dueño)"
    try:
        with connect() as conn:
            row = conn.execute("SELECT nombre FROM usuarios WHERE id=?", (uid,)).fetchone()
        return row[0] if row else "?"
    except Exception:
        return "?"


# — sesión firmada "uid.exp.firma" —
def _firmar(payload: str) -> str:
    return hmac.new(CLAVE.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _token_nuevo(uid: int) -> str:
    exp = int(time.time()) + _SESION_DIAS * 86400
    return f"{uid}.{exp}.{_firmar(f'{uid}.{exp}')}"


def _sesion_uid(token: str) -> int | None:
    """usuario_id si la cookie es válida y no expiró; None si no."""
    if not CLAVE or not token or token.count(".") != 2:
        return None
    uid_s, exp_s, firma = token.split(".")
    try:
        uid, exp = int(uid_s), int(exp_s)
    except ValueError:
        return None
    if exp <= time.time() or not hmac.compare_digest(firma, _firmar(f"{uid_s}.{exp_s}")):
        return None
    return uid


def _cookie_de_scope(scope) -> str:
    for nombre, valor in scope.get("headers", []):
        if nombre == b"cookie":
            jar = SimpleCookie()
            with contextlib.suppress(Exception):
                jar.load(valor.decode("latin-1"))
            morsel = jar.get(_COOKIE)
            return morsel.value if morsel else ""
    return ""


class AuthMiddleware:
    """Autentica y fija scope['uid'] (usuario_id de la sesión). Deja libres la
    portada y los endpoints de login/registro. Sin clave configurada, solo
    localhost (como dueño, uid 0)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        cliente = scope.get("client")
        ip = cliente[0] if cliente else ""
        if not CLAVE:
            if ip in _LOOPBACK:
                scope["uid"] = 0
                return await self.app(scope, receive, send)
            return await self._rechazar(
                scope,
                receive,
                send,
                403,
                "Acceso remoto deshabilitado: define PROFESOR_WEB_CLAVE en .env.",
            )
        if scope["type"] == "http" and scope.get("path") in _RUTAS_LIBRES:
            return await self.app(scope, receive, send)
        uid = _sesion_uid(_cookie_de_scope(scope))
        if uid is not None:
            scope["uid"] = uid
            return await self.app(scope, receive, send)
        return await self._rechazar(scope, receive, send, 401, "No autenticado.")

    async def _rechazar(self, scope, receive, send, codigo, motivo):
        if scope["type"] == "websocket":
            await receive()  # consumir websocket.connect antes de cerrar
            await send({"type": "websocket.close", "code": 4401})
            return
        resp = JSONResponse({"error": motivo}, status_code=codigo)
        await resp(scope, receive, send)


# Estadísticas del harness (backtests 2019-2026, ver storage/validar_idea_*.json).
# Se muestran con cada propuesta: el usuario debe saber que NINGÚN setup tiene
# edge validado — son setups de libro para practicar el proceso, no señales.
_STATS_SETUP = {
    "ORB": "PF histórico 1.05 (n=1594, 2019-2026) — casi neutro tras fricción. "
    "Sin edge validado por el harness.",
    "VWAP": "PF histórico 1.12 (n=1803, 2019-2026) — sin significancia estadística. "
    "Sin edge validado por el harness.",
}

_DISCLAIMER = (
    "Propuesta DIDÁCTICA para practicar el proceso (tesis, stop, R:R), no una señal "
    "con edge. Quedará registrada y el Profesor la revisará contra el mercado real."
)


def _parse_ts(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_ET)
        return dt
    except Exception:
        return None


def _vela_json(ts: str, o, h, lo, c, v) -> dict | None:
    """Vela para lightweight-charts. `time` desplazado para que el eje muestre
    hora ET (la librería pinta en UTC)."""
    dt = _parse_ts(ts)
    if dt is None:
        return None
    et = dt.astimezone(_ET)
    tiempo = int(et.timestamp() + et.utcoffset().total_seconds())
    return {
        "time": tiempo,
        "open": float(o),
        "high": float(h),
        "low": float(lo),
        "close": float(c),
        "volume": float(v or 0),
        "ts": ts,
    }


def _velas_1m(n: int = 900) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, open, high, low, close, volume FROM market_data "
            "WHERE interval='1m' ORDER BY timestamp DESC LIMIT ?",
            (n,),
        ).fetchall()
    velas = []
    for ts, o, h, lo, c, v in reversed(rows):
        vj = _vela_json(ts, o, h, lo, c, v)
        if vj:
            velas.append(vj)
    return velas


def _stale_min(velas: list[dict]) -> float:
    if not velas:
        return 9999.0
    dt = _parse_ts(velas[-1]["ts"])
    if dt is None:
        return 9999.0
    return max(0.0, (datetime.now(UTC) - dt.astimezone(UTC)).total_seconds() / 60.0)


# ── niveles de sesión (VWAP + rango de apertura) ─────────────────────────────


def _rth_hoy(velas: list[dict]) -> list[dict]:
    """Velas de la sesión regular (09:30 ET en adelante) del día ET actual."""
    hoy = datetime.now(_ET).strftime("%Y-%m-%d")
    out = []
    for v in velas:
        dt = _parse_ts(v["ts"])
        if dt is None:
            continue
        et = dt.astimezone(_ET)
        if et.strftime("%Y-%m-%d") == hoy and et.strftime("%H:%M") >= "09:30":
            out.append(v)
    return out


def _niveles(rth: list[dict]) -> dict:
    """VWAP de sesión y rango de apertura (09:30-09:45 ET). Con el feed diferido
    el volumen puede venir en 0 — en ese caso el 'VWAP' degrada a media
    acumulada del precio típico (TWAP) y se etiqueta así."""
    if not rth:
        return {}
    suma_pv = suma_v = suma_tp = 0.0
    vwap = None
    for v in rth:
        tp = (v["high"] + v["low"] + v["close"]) / 3.0
        suma_pv += tp * v["volume"]
        suma_v += v["volume"]
        suma_tp += tp
    es_twap = suma_v <= 0
    vwap = (suma_tp / len(rth)) if es_twap else (suma_pv / suma_v)

    apertura = [v for v in rth if _hora_et(v) < "09:45"]
    orb = {}
    if len(apertura) >= 10:
        orb = {
            "or_alto": max(v["high"] for v in apertura),
            "or_bajo": min(v["low"] for v in apertura),
        }
    return {"vwap": round(vwap, 2), "vwap_es_twap": es_twap, **orb}


def _hora_et(v: dict) -> str:
    dt = _parse_ts(v["ts"])
    return dt.astimezone(_ET).strftime("%H:%M") if dt else "00:00"


# ── servidor ─────────────────────────────────────────────────────────────────


class ProfesorWeb:
    COACHING_CADA_S = 900  # coaching completo cada 15 min
    ESTADO_CADA_S = 60
    STALE_MAX_MIN = 25  # con feed diferido ~10-15 min, >25 = datos muertos

    def __init__(self):
        self.ptr = ProfesorTiempoReal()
        self.clientes: set[WebSocket] = set()
        self.ultimo_ts: str | None = None
        self.propuestas_dia: set[tuple] = set()  # (fecha_et, setup, lado)
        self._t_coaching = 0.0
        self._t_estado = 0.0

    # — estado condensado para la UI —
    def estado_json(self, velas: list[dict]) -> dict:
        e = self.ptr.estado()
        ag = e["agentes"]
        ten = ag.get("TendenciaAgent", {}).get("data", {})
        stale = _stale_min(velas)
        return {
            "tipo": "estado",
            "precio": velas[-1]["close"] if velas else e["precio"],
            "regimen": ag.get("RegimeAgent", {}).get("data", {}).get("regimen", "?"),
            "t1m": ten.get("tendencia_1m", "—"),
            "t15m": ten.get("tendencia_15m", "—"),
            "t1h": ten.get("tendencia_1h", "—"),
            "consenso": ten.get("consenso", "—"),
            "vol_rel": float(
                ag.get("VolumenAgent", {}).get("data", {}).get("volumen_relativo", 0) or 0
            ),
            "sesion": ag.get("SessionAgent", {}).get("data", {}).get("momento", "?"),
            "stale_min": round(stale, 1),
            "ts": datetime.now(UTC).strftime("%H:%M UTC"),
        }

    # — detección de setups → propuestas de entrada —
    def detectar_propuesta(self, velas: list[dict]) -> dict | None:
        if _stale_min(velas) > self.STALE_MAX_MIN:
            return None  # datos muertos: no se propone sobre un mercado que no vemos
        rth = _rth_hoy(velas)
        if len(rth) < 20:
            return None
        niv = _niveles(rth)
        fecha = datetime.now(_ET).strftime("%Y-%m-%d")
        ult, prev = rth[-1], rth[-2]

        # 1) Ruptura del rango de apertura (ORB), una vez por lado y por día
        if "or_alto" in niv and _hora_et(ult) >= "09:45":
            hi, lo = niv["or_alto"], niv["or_bajo"]
            if (
                ult["close"] > hi
                and prev["close"] <= hi
                and (fecha, "ORB", "LONG") not in self.propuestas_dia
            ):
                self.propuestas_dia.add((fecha, "ORB", "LONG"))
                return self._armar_propuesta(
                    "ORB",
                    "LONG",
                    ult["close"],
                    stop=lo,
                    tesis=f"Ruptura al alza del rango de apertura ({lo:,.0f}-{hi:,.0f}) "
                    "con cierre de vela por encima.",
                )
            if (
                ult["close"] < lo
                and prev["close"] >= lo
                and (fecha, "ORB", "SHORT") not in self.propuestas_dia
            ):
                self.propuestas_dia.add((fecha, "ORB", "SHORT"))
                return self._armar_propuesta(
                    "ORB",
                    "SHORT",
                    ult["close"],
                    stop=hi,
                    tesis=f"Ruptura a la baja del rango de apertura ({lo:,.0f}-{hi:,.0f}) "
                    "con cierre de vela por debajo.",
                )

        # 2) Pullback al VWAP a favor de la pendiente, una vez por lado y por día
        vwap = niv.get("vwap")
        if vwap and len(rth) >= 45:
            vwap_antes = _niveles(rth[:-15]).get("vwap") or vwap
            pendiente_up = vwap > vwap_antes
            toco = prev["low"] <= vwap <= prev["high"] or ult["low"] <= vwap <= ult["high"]
            if (
                pendiente_up
                and toco
                and ult["close"] > vwap
                and ult["close"] > ult["open"]
                and (fecha, "VWAP", "LONG") not in self.propuestas_dia
            ):
                self.propuestas_dia.add((fecha, "VWAP", "LONG"))
                stop = min(v["low"] for v in rth[-5:])
                return self._armar_propuesta(
                    "VWAP",
                    "LONG",
                    ult["close"],
                    stop=stop,
                    tesis=f"Pullback al VWAP ({vwap:,.0f}) con pendiente alcista y vela "
                    "de reclamo cerrando por encima.",
                )
            if (
                not pendiente_up
                and toco
                and ult["close"] < vwap
                and ult["close"] < ult["open"]
                and (fecha, "VWAP", "SHORT") not in self.propuestas_dia
            ):
                self.propuestas_dia.add((fecha, "VWAP", "SHORT"))
                stop = max(v["high"] for v in rth[-5:])
                return self._armar_propuesta(
                    "VWAP",
                    "SHORT",
                    ult["close"],
                    stop=stop,
                    tesis=f"Rechazo del VWAP ({vwap:,.0f}) con pendiente bajista y vela "
                    "vendedora cerrando por debajo.",
                )
        return None

    def _armar_propuesta(self, setup, lado, entrada, stop, tesis) -> dict | None:
        riesgo = abs(entrada - stop)
        if riesgo < 1.0 or riesgo > 200.0:
            return None  # stop degenerado (hueco de datos): mejor callar que proponer basura
        objetivo = entrada + 1.5 * riesgo if lado == "LONG" else entrada - 1.5 * riesgo
        e = self.ptr.estado()
        ag = e["agentes"]
        regimen = ag.get("RegimeAgent", {}).get("data", {}).get("regimen", "?")
        consenso = ag.get("TendenciaAgent", {}).get("data", {}).get("consenso", "—")
        direccion = "BUY" if lado == "LONG" else "SELL"
        fricciones = calcular_fricciones(
            direccion,
            tesis,
            regimen,
            consenso if isinstance(consenso, str) else "—",
            e["ops_hoy"],
            precio=entrada,
            invalidacion=stop,
        )
        dec_id = self.ptr._persistir_decision(
            direccion,
            f"[{setup} web] {tesis}",
            entrada,
            stop,
            objetivo,
            regimen,
            consenso,
            " | ".join(fricciones),
            len(fricciones),
            autor="profesor",
        )
        return {
            "tipo": "propuesta",
            "setup": setup,
            "lado": lado,
            "direccion": direccion,
            "entrada": round(entrada, 2),
            "stop": round(stop, 2),
            "objetivo": round(objetivo, 2),
            "riesgo_pts": round(riesgo, 2),
            "rr": 1.5,
            "tesis": tesis,
            "fricciones": fricciones,
            "stats": _STATS_SETUP.get(setup, ""),
            "disclaimer": _DISCLAIMER,
            "dec_id": dec_id,
            "regimen": regimen,
            "ts": datetime.now(UTC).strftime("%H:%M UTC"),
        }

    # — difusión —
    async def difundir(self, msg: dict):
        muertos = []
        for ws in self.clientes:
            try:
                await ws.send_text(json.dumps(msg, ensure_ascii=False))
            except Exception:
                muertos.append(ws)
        for ws in muertos:
            self.clientes.discard(ws)

    async def bucle(self):
        while True:
            try:
                await self._tick()
            except Exception as exc:  # el bucle no debe morir por un tick malo
                print(f"[profesor_web] tick error: {exc}")
            await asyncio.sleep(5)

    async def _tick(self):
        import time

        velas = _velas_1m(400)
        if not velas:
            return
        ahora = time.monotonic()

        # velas nuevas → gráfico
        if self.ultimo_ts is None:
            self.ultimo_ts = velas[-1]["ts"]
        else:
            nuevas = [v for v in velas if v["ts"] > self.ultimo_ts]
            if nuevas:
                self.ultimo_ts = nuevas[-1]["ts"]
                await self.difundir({"tipo": "velas", "velas": nuevas})
                niv = _niveles(_rth_hoy(velas))
                if niv:
                    await self.difundir({"tipo": "niveles", **niv})
                prop = self.detectar_propuesta(velas)
                if prop:
                    await self.difundir(prop)

        if ahora - self._t_estado >= self.ESTADO_CADA_S:
            self._t_estado = ahora
            await self.difundir(self.estado_json(velas))

        if ahora - self._t_coaching >= self.COACHING_CADA_S:
            self._t_coaching = ahora
            texto = await asyncio.to_thread(self.ptr.coaching_actual)
            await self.difundir({"tipo": "profesor", "texto": texto})


PW = ProfesorWeb()

# ── el cerebro completo (Hito 5) ─────────────────────────────────────────────
# Todo lo que el motor recopila alimenta la decisión con el máximo fundamento:
# lección diaria, sentimiento, y el conocimiento del vault de Obsidian (qué
# funciona/falla por régimen, rendimiento histórico, patrones con su lección).
# Y cada decisión del DUEÑO vuelve al cerebro como nota de Obsidian enlazada.
_OC = ObsidianConsultor()


def _regimen_actual() -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT output_json FROM agent_outputs WHERE agent_name='RegimeAgent' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    if row:
        try:
            return json.loads(row[0]).get("regimen", "?")
        except Exception:
            return "?"
    return "?"


def _sentiment_reciente() -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT timestamp, score, n_titulares FROM market_sentiment ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    score = float(row[1] or 0)
    etiqueta = "alcista" if score > 0.15 else "bajista" if score < -0.15 else "neutral"
    return {"score": round(score, 2), "etiqueta": etiqueta, "n": row[2], "ts": row[0]}


def _fundamento(regimen: str, uid: int) -> dict:
    """El cerebro agregado para el contexto actual — máximo fundamento antes de decidir."""
    out: dict = {"regimen": regimen}
    lr = obtener_lesson_reciente()
    if lr:
        out["leccion_dia"] = {
            "fecha": lr.get("fecha"),
            "regimen": lr.get("regimen"),
            "patron": lr.get("patron"),
            "tarea": lr.get("tarea"),
        }
    out["sentiment"] = _sentiment_reciente()
    if _OC.disponible:
        ctx = _OC.contexto_regimen(regimen)
        out["obsidian"] = {
            "funcionan": (ctx.get("funcionan") or [])[:6],
            "fallan": (ctx.get("fallan") or [])[:6],
            "descripcion": (ctx.get("descripcion") or "")[:400],
        }
    if uid == 0:  # el perfil de trader es del motor/dueño
        tp = obtener_trader_profile()
        if tp:
            out["perfil"] = {
                "total_ops": tp.get("total_ops"),
                "win_rate": tp.get("win_rate"),
                "estrategia_rec": tp.get("estrategia_rec"),
                "horario_rec": tp.get("horario_rec"),
            }
    return out


def _fundamento_decision(regimen: str, direccion: str) -> dict | None:
    """Lo que el cerebro sabe sobre operar ESTA dirección en ESTE régimen."""
    if not _OC.disponible:
        return None
    return {
        "rendimiento": _OC.rendimiento_regimen(regimen, direccion),
        "patron": _OC.patron_similar(direccion, regimen),
    }


def _escribir_nota_decision(
    direccion, tesis, invalidacion, objetivo, regimen, fricciones, fund
) -> None:
    """Complementa el cerebro de Obsidian: una nota enlazada por decisión del
    DUEÑO (no de alumnos), integrada al grafo por el wikilink al régimen."""
    if not _OC.disponible or _OC._vault is None:
        return
    try:
        carpeta = _OC._vault / "Profesor" / "decisiones"
        carpeta.mkdir(parents=True, exist_ok=True)
        ahora = datetime.now(UTC)
        nombre = f"dec-{ahora.strftime('%Y%m%d-%H%M%S')}.md"
        inval = f"{invalidacion:,.2f}" if invalidacion else "—"
        obj = f"{objetivo:,.2f}" if objetivo else "—"
        L = [
            "---",
            "tipo: decision-profesor",
            f"fecha: {ahora.isoformat()}",
            f"direccion: {direccion}",
            f"regimen: {regimen}",
            "---",
            f"# Decisión {direccion} — {ahora.strftime('%Y-%m-%d %H:%M')} UTC",
            "",
            f"**Tesis:** {tesis}",
            f"**Invalidación:** {inval} | **Objetivo:** {obj}",
            f"**Régimen:** [[regimen-{regimen}]]",
            "",
            "## Fundamento (lo que el cerebro sabe)",
        ]
        if fund and fund.get("rendimiento"):
            r = fund["rendimiento"]
            L.append(
                f"- Histórico {regimen}/{direccion}: {r.get('wins', 0)}W/{r.get('losses', 0)}L "
                f"(WR {r.get('win_rate', 0) * 100:.0f}%), PnL {r.get('pnl', 0):+.0f} "
                f"en {r.get('total_ops', 0)} ops."
            )
        if fund and fund.get("patron", {}).get("leccion"):
            L.append(f"- Patrón similar: {fund['patron']['leccion']}")
        L += ["", "## Fricciones señaladas"]
        L += [f"- {f}" for f in (fricciones or ["(ninguna)"])]
        L += ["", "> Revísala luego en [[diario-decisiones]] contra el mercado real."]
        (carpeta / nombre).write_text("\n".join(L), encoding="utf-8")
    except Exception:
        pass  # el cerebro de Obsidian nunca debe romper el flujo


def _resp_sesion(uid: int):
    resp = JSONResponse({"ok": True, "nombre": _nombre_usuario(uid), "es_dueno": uid == 0})
    resp.set_cookie(
        _COOKIE, _token_nuevo(uid), max_age=_SESION_DIAS * 86400, httponly=True, samesite="lax"
    )
    return resp


def _rate_limited(request):
    """True si esta IP superó 5 intentos fallidos en el último minuto."""
    ip = request.client.host if request.client else "?"
    ahora = time.time()
    intentos = _INTENTOS.setdefault(ip, [])
    intentos[:] = [t for t in intentos if ahora - t < 60]
    return len(intentos) >= 5, intentos, ahora


async def pagina(request):
    if CLAVE and _sesion_uid(request.cookies.get(_COOKIE, "")) is None:
        return FileResponse(_STATIC / "login.html")
    return FileResponse(_STATIC / "index.html")


async def api_login(request):
    """Login del dueño (clave maestra) o de un alumno (nombre + contraseña)."""
    limitado, intentos, ahora = _rate_limited(request)
    if limitado:
        return JSONResponse({"error": "Demasiados intentos. Espera un minuto."}, status_code=429)
    try:
        datos = await request.json()
    except Exception:
        return JSONResponse({"error": "Cuerpo JSON inválido."}, status_code=400)
    if not CLAVE:
        return JSONResponse({"error": "Login deshabilitado (modo local)."}, status_code=400)
    clave = str(datos.get("clave", ""))
    nombre = str(datos.get("nombre", "")).strip()
    if datos.get("modo") == "dueno" or not nombre:
        if hmac.compare_digest(clave.encode(), CLAVE.encode()):
            return _resp_sesion(0)
    else:
        uid = await asyncio.to_thread(_verificar_usuario, nombre, clave)
        if uid is not None:
            return _resp_sesion(uid)
    intentos.append(ahora)
    return JSONResponse({"error": "Credenciales incorrectas."}, status_code=401)


async def api_registro(request):
    """Alta de un alumno (nombre + contraseña). Se puede desactivar con
    PROFESOR_WEB_REGISTRO=0 en .env."""
    if not CLAVE:
        return JSONResponse({"error": "Registro deshabilitado (modo local)."}, status_code=400)
    if not _REGISTRO_ABIERTO:
        return JSONResponse(
            {"error": "El registro está cerrado. Pide una cuenta al administrador."},
            status_code=403,
        )
    limitado, intentos, ahora = _rate_limited(request)
    if limitado:
        return JSONResponse({"error": "Demasiados intentos. Espera un minuto."}, status_code=429)
    try:
        datos = await request.json()
    except Exception:
        return JSONResponse({"error": "Cuerpo JSON inválido."}, status_code=400)
    uid, msg = await asyncio.to_thread(
        _crear_usuario, str(datos.get("nombre", "")), str(datos.get("clave", ""))
    )
    if uid is None:
        intentos.append(ahora)
        return JSONResponse({"error": msg}, status_code=400)
    return _resp_sesion(uid)


async def api_logout(request):
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(_COOKIE)
    return resp


async def api_yo(request):
    uid = request.scope.get("uid", 0)
    return JSONResponse(
        {
            "usuario_id": uid,
            "nombre": _nombre_usuario(uid),
            "es_dueno": uid == 0,
            "registro_abierto": _REGISTRO_ABIERTO,
        }
    )


async def api_estado(request):
    return JSONResponse(PW.estado_json(_velas_1m(5)))


async def api_velas(request):
    n = min(int(request.query_params.get("n", 400)), 2000)
    velas = _velas_1m(n)
    niv = _niveles(_rth_hoy(velas))
    return JSONResponse({"velas": velas, "niveles": niv})


async def api_coaching(request):
    texto = await asyncio.to_thread(PW.ptr.coaching_actual)
    return JSONResponse({"texto": texto})


async def api_propuesta(request):
    """Hito 2: el usuario propone SU idea y el Profesor la evalúa (fricciones,
    sin aprobar ni predecir). Reusa evaluar_propuesta → persiste como decisión
    del alumno humano y alimenta el reporte semanal y las tareas de la Escuela."""
    try:
        datos = await request.json()
    except Exception:
        return JSONResponse({"error": "Cuerpo JSON inválido."}, status_code=400)
    direccion = str(datos.get("direccion", "")).upper()
    direccion = {"LONG": "BUY", "SHORT": "SELL"}.get(direccion, direccion)
    if direccion not in ("BUY", "SELL"):
        return JSONResponse({"error": "direccion debe ser LONG o SHORT."}, status_code=400)
    tesis = str(datos.get("tesis", "")).strip()
    if len(tesis) < 10:
        return JSONResponse(
            {"error": "Escribe tu tesis en una frase (la primera lección del proceso)."},
            status_code=400,
        )

    def _num(clave):
        v = datos.get(clave)
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    uid = request.scope.get("uid", 0)
    inval, obj = _num("invalidacion"), _num("objetivo")
    texto = await asyncio.to_thread(
        PW.ptr.evaluar_propuesta, direccion, tesis, inval, obj, False, uid
    )
    # Fundamento del cerebro para ESTA decisión (máximo contexto) y, si es el
    # dueño, complementar el cerebro de Obsidian con una nota enlazada.
    regimen = await asyncio.to_thread(_regimen_actual)
    fund = await asyncio.to_thread(_fundamento_decision, regimen, direccion)
    if uid == 0:
        fricciones = calcular_fricciones(direccion, tesis, regimen, "—", 0, invalidacion=inval)
        await asyncio.to_thread(
            _escribir_nota_decision, direccion, tesis, inval, obj, regimen, fricciones, fund
        )
    return JSONResponse({"texto": texto, "fundamento": fund, "regimen": regimen})


async def api_fundamento(request):
    """El cerebro completo agregado: lección diaria, sentimiento, conocimiento
    de Obsidian por régimen y (dueño) el perfil del motor."""
    uid = request.scope.get("uid", 0)
    regimen = await asyncio.to_thread(_regimen_actual)
    return JSONResponse(await asyncio.to_thread(_fundamento, regimen, uid))


async def api_escuela(request):
    uid = request.scope.get("uid", 0)

    def _lista():
        hechas = escuela.completadas(uid)
        actual = escuela.leccion_actual(uid)
        return {
            "total": len(escuela.LECCIONES),
            "hechas": len(hechas),
            "lecciones": [
                {
                    "id": lec.id,
                    "modulo": lec.modulo,
                    "titulo": lec.titulo,
                    "hecha": lec.id in hechas,
                    "actual": actual is not None and lec.id == actual.id,
                    "tiene_tarea": bool(lec.tarea),
                }
                for lec in escuela.LECCIONES
            ],
        }

    return JSONResponse(await asyncio.to_thread(_lista))


async def api_leccion(request):
    lec = escuela._POR_ID.get(request.path_params["lid"])
    if lec is None:
        return JSONResponse({"error": "Lección desconocida."}, status_code=404)
    uid = request.scope.get("uid", 0)
    texto = await asyncio.to_thread(escuela.render_leccion, lec, uid)
    return JSONResponse({"id": lec.id, "titulo": lec.titulo, "texto": texto})


async def api_leccion_completar(request):
    uid = request.scope.get("uid", 0)
    ok, msg = await asyncio.to_thread(escuela.completar, request.path_params["lid"], uid)
    return JSONResponse({"ok": ok, "mensaje": msg})


async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    PW.clientes.add(ws)
    try:
        # bienvenida: estado + coaching inicial para no esperar al próximo ciclo
        velas = _velas_1m(5)
        await ws.send_text(json.dumps(PW.estado_json(velas), ensure_ascii=False))
        texto = await asyncio.to_thread(PW.ptr.coaching_actual)
        await ws.send_text(json.dumps({"tipo": "profesor", "texto": texto}, ensure_ascii=False))
        while True:
            await ws.receive_text()  # el cliente no manda nada aún; mantiene viva la conexión
    except Exception:
        pass
    finally:
        PW.clientes.discard(ws)


@contextlib.asynccontextmanager
async def _vida(app):
    _asegurar_usuarios()
    tarea = asyncio.create_task(PW.bucle())
    yield
    tarea.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await tarea


app = Starlette(
    routes=[
        Route("/", pagina),
        Route("/api/login", api_login, methods=["POST"]),
        Route("/api/registro", api_registro, methods=["POST"]),
        Route("/api/logout", api_logout, methods=["POST"]),
        Route("/api/yo", api_yo),
        Route("/api/estado", api_estado),
        Route("/api/velas", api_velas),
        Route("/api/coaching", api_coaching),
        Route("/api/fundamento", api_fundamento),
        Route("/api/propuesta", api_propuesta, methods=["POST"]),
        Route("/api/escuela", api_escuela),
        Route("/api/escuela/{lid}", api_leccion),
        Route("/api/escuela/{lid}/completar", api_leccion_completar, methods=["POST"]),
        WebSocketRoute("/ws", ws_endpoint),
    ],
    lifespan=_vida,
)
app = AuthMiddleware(app)


def _ip_lan() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Profesor ATLAS en el navegador")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not CLAVE:
        print(
            "ERROR: para exponer el Profesor fuera de localhost define "
            "PROFESOR_WEB_CLAVE en .env (es la clave de acceso de la web)."
        )
        sys.exit(1)
    print(f"Profesor web en http://{args.host}:{args.port}")
    if args.host == "0.0.0.0":
        ip = _ip_lan()
        if ip:
            print(f"  · desde otro dispositivo de tu red: http://{ip}:{args.port}")
        print("  · acceso protegido por PROFESOR_WEB_CLAVE" if CLAVE else "")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
