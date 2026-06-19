"""Pestaña Mission Control — centro de control visual en tiempo real."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytz
import streamlit as st

from data.db import connect, leer_heartbeat

EASTERN = pytz.timezone("America/New_York")
COLOMBIA = pytz.timezone("America/Bogota")
TICK_SIZE = 0.25
TICK_VALUE = 0.50

_cfg_path = Path(__file__).parent.parent / "config.yaml"


def _leer_umbral() -> float:
    try:
        cfg = yaml.safe_load(_cfg_path.read_text())
        return float(cfg.get("sistema", {}).get("confianza_minima", 0.55))
    except Exception:
        return 0.55


# ── Helpers de datos ──────────────────────────────────────────────────────────


def _precio_actual() -> float:
    with connect() as conn:
        row = conn.execute(
            "SELECT close FROM market_data ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    return float(row[0]) if row else 0.0


def _precio_ayer() -> float:
    with connect() as conn:
        rows = conn.execute(
            "SELECT close FROM market_data ORDER BY timestamp DESC LIMIT 2"
        ).fetchall()
    return float(rows[1][0]) if len(rows) >= 2 else 0.0


def _volatilidad_atr() -> float:
    with connect() as conn:
        rows = conn.execute(
            "SELECT high, low FROM market_data ORDER BY timestamp DESC LIMIT 14"
        ).fetchall()
    if len(rows) < 2:
        return 0.0
    rangos = [abs(float(r[0]) - float(r[1])) for r in rows]
    return sum(rangos) / len(rangos)


def _estado_sesion() -> str:
    ahora_ny = datetime.now(EASTERN)
    wd = ahora_ny.weekday()
    hora = ahora_ny.hour + ahora_ny.minute / 60
    if wd >= 5:
        return "Fin de semana"
    if hora < 4.0:
        return "Noche"
    if hora < 9.5:
        return "Pre-market"
    if hora < 16.0:
        return "Abierta"
    return "Cerrada"


def _motor_activo() -> tuple[bool, str]:
    try:
        hb = leer_heartbeat()
        if not hb:
            return False, "Sin actividad"
        segundos = int((datetime.now() - hb["ultimo_ciclo"]).total_seconds())
        if segundos < 120:
            return True, f"hace {segundos}s"
        return False, f"hace {segundos // 60} min"
    except Exception:
        return False, "—"


def _stats_autonomos_hoy() -> dict:
    # Filtra por fecha_cierre (no apertura) para contar trades cerrados hoy.
    hoy = datetime.now(UTC).strftime("%Y-%m-%d")
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre LIKE ? AND fecha_cierre IS NOT NULL "
            "AND pnl IS NOT NULL ORDER BY fecha_cierre ASC",
            (hoy + "%",),
        ).fetchall()
    if not rows:
        return {"total": 0, "wins": 0, "losses": 0, "pnl": 0.0, "racha": 0, "racha_tipo": ""}
    pnls = [float(r[0]) for r in rows]
    # Usar pnl > 0 / < 0 en vez de motivo_cierre para soportar todos los motivos
    wins = sum(1 for p in pnls if p > 0)
    losses = sum(1 for p in pnls if p < 0)
    # Racha actual por signo de pnl
    racha = 0
    racha_tipo = ""
    for p in reversed(pnls):
        if racha == 0:
            racha_tipo = "W" if p > 0 else "L"
            racha = 1
        elif (racha_tipo == "W" and p > 0) or (racha_tipo == "L" and p <= 0):
            racha += 1
        else:
            break
    return {
        "total": len(rows),
        "wins": wins,
        "losses": losses,
        "pnl": sum(pnls),
        "racha": racha,
        "racha_tipo": racha_tipo,
    }


def _operacion_activa_autonoma():
    with connect() as conn:
        return conn.execute(
            "SELECT id, fecha_apertura, direccion, precio_entrada, tamano, "
            "stop, take, estrategia_principal, razon_entrada, contexto_mercado "
            "FROM trades WHERE autonoma=1 AND fecha_cierre IS NULL "
            "ORDER BY fecha_apertura DESC LIMIT 1"
        ).fetchone()


def _historial_autonomo(n: int = 20):
    with connect() as conn:
        return conn.execute(
            "SELECT id, fecha_apertura, direccion, estrategia_principal, "
            "precio_entrada, precio_salida, pnl, motivo_cierre, contexto_mercado "
            "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT ?",
            (n,),
        ).fetchall()


def _activity_log(n: int = 50):
    with connect() as conn:
        return conn.execute(
            "SELECT timestamp, tipo, agente, mensaje FROM activity_log "
            "ORDER BY timestamp DESC LIMIT ?",
            (n,),
        ).fetchall()


def _ultimo_output_agente(nombre: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT output_json, timestamp FROM agent_outputs "
            "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
            (nombre,),
        ).fetchone()
    if not row:
        return None
    return {"data": json.loads(row[0]), "ts": row[1]}


# ── Render barra de estado ────────────────────────────────────────────────────


@st.fragment(run_every=10)
def _render_status_bar():
    precio = _precio_actual()
    ayer = _precio_ayer()
    cambio = precio - ayer
    atr = _volatilidad_atr()
    sesion = _estado_sesion()
    activo, texto_motor = _motor_activo()
    ahora_ny = datetime.now(EASTERN).strftime("%I:%M %p ET")

    if atr < 15:
        vol_icon = "🟢"
        vol_txt = "Baja"
    elif atr < 40:
        vol_icon = "🟡"
        vol_txt = "Media"
    else:
        vol_icon = "🔴"
        vol_txt = "Alta"

    sesion_icons = {
        "Abierta": "🟢",
        "Pre-market": "🟡",
        "Cerrada": "🔴",
        "Fin de semana": "⛔",
        "Noche": "🌙",
    }
    sesion_icon = sesion_icons.get(sesion, "⚪")

    motor_icon = "🟢" if activo else "🔴"

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("NQ Actual", f"{precio:,.2f}", f"{cambio:+.2f}")
    c2.metric(f"{sesion_icon} Sesión", sesion)
    c3.metric("🕐 Hora NY", ahora_ny)
    c4.metric(f"{vol_icon} Volatilidad", f"ATR {atr:.0f} pts", vol_txt)
    c5.metric(f"{motor_icon} ATLAS", "Activo" if activo else "Inactivo")
    c6.metric("Última vela", texto_motor)


# ── Render panel izquierdo ────────────────────────────────────────────────────


def _render_left_panel(stats: dict):
    st.markdown("### 🎮 Control")

    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("▶ INICIAR ATLAS", use_container_width=True, type="primary"):
            st.info("Ejecuta en terminal:\n```\npython core/atlas_runner.py\n```")
    with col_b:
        if st.button("⏸ PAUSAR", use_container_width=True):
            st.info("Detén el proceso atlas_runner.py con Ctrl+C en la terminal.")

    if st.button("🧠 ENTRENAR AHORA", use_container_width=True):
        with st.spinner("Reentrenando..."):
            try:
                from training.retrain_scheduler import reentrenar_modelos

                resultado = reentrenar_modelos()
                status = resultado.get("status")
                if status == "completado":
                    st.success(f"Modelo actualizado: {resultado.get('acc_nueva', 0):.1%}")
                elif status == "skipped":
                    st.warning(resultado.get("razon", "Sin datos suficientes"))
                else:
                    st.error(str(resultado))
            except Exception as exc:
                st.error(f"Error: {exc}")

    if st.button("📊 VER BACKTESTING", use_container_width=True):
        st.info("Abre la pestaña 📈 Métricas para ver el rendimiento histórico.")

    st.divider()
    st.markdown("### 📊 Hoy (ATLAS)")

    total = stats["total"]
    wins = stats["wins"]
    losses = stats["losses"]
    pnl = stats["pnl"]
    racha = stats["racha"]
    racha_t = stats["racha_tipo"]

    win_pct = (wins / total * 100) if total > 0 else 0

    with st.container(border=True):
        r1c1, r1c2 = st.columns(2)
        r1c1.metric("Operaciones", total)
        r1c2.metric("PnL del día", f"${pnl:+,.2f}")

        r2c1, r2c2 = st.columns(2)
        r2c1.metric("Ganadoras", f"{wins} ({win_pct:.0f}%)")
        r2c2.metric("Perdedoras", losses)

        racha_label = f"{racha} {'wins' if racha_t == 'W' else 'losses'}" if racha else "—"
        racha_color = ":green" if racha_t == "W" else ":red"
        st.markdown(
            f"**Racha actual:** {racha_color}[{racha_label}]" if racha else "**Racha actual:** —"
        )


# ── Render panel derecho ──────────────────────────────────────────────────────


@st.fragment(run_every=10)
def _render_right_panel(signal_out: dict):
    op = _operacion_activa_autonoma()
    precio_actual = _precio_actual()

    if op:
        (
            trade_id,
            fecha_ap,
            direccion,
            precio_entrada,
            tamano,
            stop,
            take,
            estrategia,
            razon,
            contexto,
        ) = op

        precio_entrada = float(precio_entrada)
        stop = float(stop or (precio_entrada * 0.99))
        take = float(take or (precio_entrada * 1.01))

        if direccion == "BUY":
            pnl_float = (precio_actual - precio_entrada) * 2.0
        else:
            pnl_float = (precio_entrada - precio_actual) * 2.0

        # Tiempo abierta
        try:
            ts_ap = datetime.fromisoformat(fecha_ap.replace("Z", "+00:00"))
            mins = int((datetime.now(UTC) - ts_ap).total_seconds() / 60)
            tiempo_txt = f"{mins} min"
        except Exception:
            tiempo_txt = "—"

        dir_icon = "📈" if direccion == "BUY" else "📉"
        st.markdown(f"### {dir_icon} Operación #{trade_id} abierta — {direccion}")

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Entrada", f"{precio_entrada:,.2f}")
        c2.metric("Precio actual", f"{precio_actual:,.2f}")
        c3.metric("PnL flotante", f"${pnl_float:+,.2f}")
        c4.metric("Tiempo abierta", tiempo_txt)

        # Barra de progreso stop → take
        rango_total = abs(take - stop)
        if rango_total > 0:
            if direccion == "BUY":
                pos_relativa = (precio_actual - stop) / rango_total
            else:
                pos_relativa = (stop - precio_actual) / rango_total
            pos_relativa = max(0.0, min(1.0, pos_relativa))
        else:
            pos_relativa = 0.5

        st.markdown(f"**Stop** `{stop:,.0f}` ←[progreso]→ `{take:,.0f}` **Take**")
        st.progress(pos_relativa, text=f"Precio actual: {precio_actual:,.2f}")

        with st.container(border=True):
            st.caption(f"**Estrategia:** {estrategia or '—'}")
            if razon:
                st.caption(f"**Razón de entrada:** {razon[:200]}")

    else:
        st.markdown("### 🎯 Sin operación activa")
        senal = signal_out.get("senal", "HOLD")
        confianza = float(signal_out.get("confianza", 0.0))
        explicacion = signal_out.get("explicacion", "")

        if senal == "BUY":
            st.success(f"🟢 Señal actual: **BUY** — Confianza: {confianza:.0%}")
        elif senal == "SELL":
            st.error(f"🔴 Señal actual: **SELL** — Confianza: {confianza:.0%}")
        else:
            st.warning("🟡 Señal actual: **HOLD** — Sin condiciones claras")

        if explicacion:
            st.caption(explicacion[:300])

        umbral = _leer_umbral()
        if confianza >= umbral and senal in ("BUY", "SELL"):
            st.info(
                f"ATLAS abrirá operación cuando se cumpla confianza ≥ {umbral:.0%}. "
                f"Confianza actual: {confianza:.0%} ✅"
            )
        else:
            st.caption(f"Umbral mínimo para operar: {umbral:.0%} — actual: {confianza:.0%}")

        # ── Desglose de confianza (5 factores) ───────────────────────────
        desglose = signal_out.get("desglose_confianza", {})
        if desglose:
            f1 = desglose.get("f1_tecnico", 0)
            f2 = desglose.get("f2_prediccion", 0)
            f3 = desglose.get("f3_consenso", 0)
            f4 = desglose.get("f4_regimen", 0)
            f5 = desglose.get("f5_sesion", 0)
            with st.container(border=True):
                st.caption("**Desglose de confianza:**")
                lineas = (
                    f"Confianza total: **{confianza:.0%}** (umbral operar: {umbral:.0%})\n\n"
                    f"├─ Técnico:      {f1:.0%} de 30% posible\n\n"
                    f"├─ Predicción:   {f2:.0%} de 20% posible\n\n"
                    f"├─ Consenso:     {f3:.0%} de 25% posible\n\n"
                    f"├─ Régimen:      {f4:.0%} de 15% posible\n\n"
                    f"└─ Sesión:       {f5:.0%} de 10% posible"
                )
                st.markdown(lineas)
                st.progress(
                    min(confianza / umbral, 1.0), text=f"{confianza:.0%} / {umbral:.0%} umbral"
                )

        # ── Contexto de mercado (nuevos agentes) ─────────────────────────
        regimen = signal_out.get("regimen_actual")
        momento = signal_out.get("momento_sesion")
        ev_macro = signal_out.get("eventos_macro")

        if regimen or momento:
            st.divider()
            st.markdown("**Contexto de mercado ahora:**")
            ctx1, ctx2, ctx3 = st.columns(3)

            REGIMEN_ICONS = {
                "TENDENCIA_ALCISTA_FUERTE": "📈",
                "TENDENCIA_BAJISTA_FUERTE": "📉",
                "RANGO_LATERAL": "🌊",
                "SOBREEXTENDIDO": "⚡",
                "ALTA_VOLATILIDAD": "🔴",
            }
            MOMENTO_ICONS = {
                "PRE_MARKET": "🌅",
                "APERTURA": "🔔",
                "MEDIA_MANANA": "⭐",
                "ALMUERZO_NY": "🚫",
                "TARDE": "🌇",
                "CIERRE": "🔒",
                "FIN_SEMANA": "⛔",
            }
            r_icon = REGIMEN_ICONS.get(regimen, "⚪")
            m_icon = MOMENTO_ICONS.get(momento, "⏰")

            ctx1.metric(f"{r_icon} Régimen", (regimen or "—").replace("_", " ").title())
            ctx2.metric(f"{m_icon} Sesión", (momento or "—").replace("_", " ").title())
            if ev_macro:
                ctx3.metric(
                    "📅 Próximo evento",
                    ev_macro.get("nombre", "—")[:22],
                    ev_macro.get("hora_ny", ""),
                )
            else:
                ctx3.metric("📅 Macro", "Sin eventos")


# ── Feed de actividad ─────────────────────────────────────────────────────────


@st.fragment(run_every=10)
def _render_activity_feed():
    st.markdown("### 📡 Feed de actividad en vivo")
    rows = _activity_log(50)
    if not rows:
        st.info("El motor aún no ha registrado actividad. Ejecuta `python core/atlas_runner.py`")
        return

    iconos = {
        "CICLO": "🔍",
        "TRADE_OPEN": "✅",
        "TRADE_CLOSE": "🏆",
        "MODEL": "🧠",
        "INIT": "🚀",
        "WARN": "⚠️",
        "ERROR": "❌",
        "REGIMEN": "🌊",
        "SESION": "⏰",
        "MACRO": "📅",
    }

    lines = []
    for ts_str, tipo, _agente, mensaje in rows:
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            ts_col = ts.astimezone(COLOMBIA).strftime("%H:%M")
        except Exception:
            ts_col = ts_str[:5]
        icon = iconos.get(tipo, "•")

        if tipo == "TRADE_CLOSE":
            color = "green" if "WIN" in mensaje else "red"
            lines.append(f":{color}[[{ts_col}] {icon} {tipo} | {mensaje}]")
        elif tipo == "TRADE_OPEN":
            lines.append(f":blue[[{ts_col}] {icon} {tipo} | {mensaje}]")
        elif tipo in ("ERROR", "WARN"):
            lines.append(f":orange[[{ts_col}] {icon} {tipo} | {mensaje}]")
        else:
            lines.append(f"[{ts_col}] {icon} {tipo} | {mensaje}")

    with st.container(height=320, border=True):
        for line in lines:
            st.markdown(line)


# ── Historial autónomo ────────────────────────────────────────────────────────


def _render_historial_autonomo():
    st.markdown("### 📋 Últimas 20 operaciones autónomas")
    rows = _historial_autonomo(20)
    if not rows:
        st.info("ATLAS aún no ha cerrado operaciones autónomas.")
        return

    import pandas as pd

    data = []
    for row in rows:
        (tid, fecha_ap, direc, estrategia, entrada, salida, pnl, motivo, contexto) = row
        pnl_val = float(pnl or 0)
        data.append(
            {
                "#": tid,
                "Hora": (fecha_ap or "")[:16],
                "Dir": direc or "—",
                "Estrategia": estrategia or "—",
                "Entrada": f"{float(entrada):,.2f}" if entrada else "—",
                "Salida": f"{float(salida):,.2f}" if salida else "—",
                "PnL": f"${pnl_val:+,.2f}",
                "Resultado": motivo or "—",
                "Contexto": (contexto or "")[:50],
            }
        )

    df = pd.DataFrame(data)

    def _color_row(row):
        if "WIN" in str(row["Resultado"]):
            return ["background-color: #1a3a1a"] * len(row)
        if "LOSS" in str(row["Resultado"]):
            return ["background-color: #3a1a1a"] * len(row)
        return [""] * len(row)

    styled = df.style.apply(_color_row, axis=1)
    st.dataframe(styled, use_container_width=True, hide_index=True)


# ── Acordeones de agentes ─────────────────────────────────────────────────────


def _render_agent_accordion():
    st.markdown("### 🤖 Razonamiento de agentes (último análisis)")

    agentes = [
        ("TechnicalAgent", "📐 TechnicalAgent"),
        ("PredictionAgent", "🔮 PredictionAgent"),
        ("RiskAgent", "🛡️ RiskAgent"),
        ("SignalAgent", "🎯 SignalAgent"),
    ]

    for nombre, label in agentes:
        with st.expander(label):
            out = _ultimo_output_agente(nombre)
            if not out:
                st.caption("Sin datos aún.")
                continue
            st.caption(f"Último análisis: {out['ts'][:19]}")
            data = out["data"]
            for k, v in data.items():
                if isinstance(v, dict):
                    st.markdown(f"**{k}:**")
                    for kk, vv in v.items():
                        st.markdown(f"  - `{kk}`: {vv}")
                elif isinstance(v, list):
                    st.markdown(f"**{k}:** {', '.join(str(x) for x in v)}")
                else:
                    st.markdown(f"**{k}:** {v}")


# ── Entry point ───────────────────────────────────────────────────────────────


def render_mission_control(signal_out: dict):
    # Barra de estado global
    with st.container(border=True):
        _render_status_bar()

    st.divider()

    # Panel principal: izquierda + derecha
    col_left, col_right = st.columns([3, 7])
    stats = _stats_autonomos_hoy()

    with col_left:
        _render_left_panel(stats)

    with col_right:
        _render_right_panel(signal_out)

    st.divider()
    _render_activity_feed()

    st.divider()
    _render_historial_autonomo()

    st.divider()
    _render_agent_accordion()
