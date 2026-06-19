import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import json
from datetime import datetime

import pandas as pd
import pandas_ta as ta
import plotly.graph_objects as go
import pytz
import streamlit as st

from data.db import connect

EASTERN = pytz.timezone("America/New_York")
TICK_SIZE = 0.25
TICK_VALUE = 0.50  # MNQ $/tick/contrato


# ── Helpers ───────────────────────────────────────────────────────────────────


def _now_et():
    return datetime.now(EASTERN)


def _session_status():
    now = _now_et()
    if now.weekday() >= 5:
        return "Fin de semana", "🔴"
    h, m = now.hour, now.minute
    if h < 9 or (h == 9 and m < 30):
        return "Pre-market", "🟡"
    if (h == 9 and m >= 30) or (9 < h < 16):
        return "Abierta", "🟢"
    return "Cerrada / Fuera de horario", "🔴"


def _volatility_label(df):
    try:
        atr = ta.atr(df["high"], df["low"], df["close"], length=14)
        current = float(atr.iloc[-1])
        avg = float(atr.tail(480).mean())  # ~20 días horarios
        ratio = current / avg if avg > 0 else 1.0
        if ratio < 0.5:
            return "🟢 Baja"
        if ratio < 1.5:
            return "🟡 Media"
        return "🔴 Alta"
    except Exception:
        return "⚪ Desconocida"


def _get_today_ops_count():
    today = datetime.now().strftime("%Y-%m-%d")
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM trades "
            "WHERE fecha_apertura LIKE ? AND fecha_cierre IS NOT NULL "
            "AND (simulado IS NULL OR simulado = 0)",
            (today + "%",),
        ).fetchone()
    return int(row[0]) if row else 0


# ── Mejora 2: Barra de estado del mercado ─────────────────────────────────────


def _render_market_bar(df):
    if df.empty:
        return
    price = float(df["close"].iloc[-1])
    prev = float(df["close"].iloc[-2]) if len(df) > 1 else price
    chg = price - prev
    chg_pct = chg / prev * 100 if prev > 0 else 0.0
    arrow = "▲" if chg >= 0 else "▼"
    chg_clr = "#26a69a" if chg >= 0 else "#ef5350"

    session, sess_icon = _session_status()
    hora_ny = _now_et().strftime("%I:%M %p")
    vol_label = _volatility_label(df)

    st.markdown(
        f"""<div style="background:#1a1a2e;border:1px solid #333;border-radius:8px;
                        padding:10px 20px;margin-bottom:12px;
                        display:flex;justify-content:space-between;
                        align-items:center;flex-wrap:wrap;gap:8px">
            <span style="font-size:1.05rem;font-weight:bold">
                NQ: {price:,.0f}
                <span style="color:{chg_clr}"> {arrow} {abs(chg):,.0f} pts ({chg_pct:+.2f}%) hoy</span>
            </span>
            <span>Sesión: {sess_icon} <b>{session}</b></span>
            <span>Hora NY: <b>{hora_ny}</b></span>
            <span>Volatilidad: <b>{vol_label}</b></span>
        </div>""",
        unsafe_allow_html=True,
    )


# ── Mejora 1: Semáforo de decisión ────────────────────────────────────────────


def _render_semaforo(results, df):
    sig = results.get("signal", {})
    risk = results.get("risk", {})
    tech = results.get("tech", {})
    pred = results.get("pred", {})

    senal = sig.get("senal", "HOLD")
    confianza = float(sig.get("confianza", 0))
    riesgo_ok = bool(risk.get("operar", False))
    price = float(df["close"].iloc[-1]) if not df.empty else 0.0
    stop = float(risk.get("stop_loss", 0))
    take = float(risk.get("take_profit", 0))
    contratos = int(risk.get("tamano_posicion", 1))

    tech_score = float(tech.get("score", 0)) if "error" not in tech else 0.0
    pred_dir = pred.get("direccion_esperada", "lateral") if "error" not in pred else "lateral"

    has_signal = senal in ("BUY", "SELL")
    high_conf = confianza >= 0.6
    tech_aligned = (senal == "BUY" and tech_score > 0.1) or (senal == "SELL" and tech_score < -0.1)
    pred_aligned = (senal == "BUY" and pred_dir == "alcista") or (
        senal == "SELL" and pred_dir == "bajista"
    )

    conditions = [
        (f"Señal {senal} detectada", has_signal),
        (f"Confianza {confianza:.0%}", high_conf),
        ("Riesgo aprobado", riesgo_ok),
        ("Análisis técnico alineado", tech_aligned),
        ("Predicción LSTM alineada", pred_aligned),
    ]
    n_ok = sum(v for _, v in conditions)

    if has_signal and high_conf and riesgo_ok:
        light = "green"
    elif has_signal and (high_conf or riesgo_ok):
        light = "orange"
    else:
        light = "red"

    col_main, col_conds = st.columns([2, 3])

    with col_main:
        with st.container(border=True):
            if light == "green":
                st.markdown("## ✅ ENTRA")
                dir_emoji = "🟢" if senal == "BUY" else "🔴"
                st.markdown(f"**{dir_emoji} {senal}** | Precio: **{price:,.0f}**")
                st.markdown(f"Stop: **{stop:,.0f}** | Take: **{take:,.0f}** | **{contratos} MNQ**")
            elif light == "orange":
                st.markdown("## ⚠️ PRECAUCIÓN")
                st.markdown(f"Señal débil — **{senal}** con {confianza:.0%}")
                st.caption("Espera más confirmación antes de entrar.")
            else:
                st.markdown("## 🔴 NO ENTRES")
                if not has_signal:
                    st.markdown("**Razón:** Sin señal clara")
                elif not riesgo_ok:
                    st.markdown("**Razón:** Riesgo no aprobado")
                else:
                    st.markdown("**Razón:** Condiciones insuficientes")

    with col_conds:
        with st.container(border=True):
            st.markdown(f"**Condiciones ({n_ok}/5 cumplidas):**")
            for label, ok in conditions:
                icon = "✅" if ok else "❌"
                st.markdown(f"{icon} {label}")

    st.divider()


# ── Mejora 3: Paneles de agentes rediseñados ──────────────────────────────────


def _render_tech_panel(tech):
    with st.container(border=True):
        st.subheader("🔍 Análisis Técnico")
        if "error" in tech:
            st.error(f"Error: {tech['error']}")
            return

        score = float(tech.get("score", 0))
        rsi = float(tech.get("rsi", 50))
        macd = float(tech.get("macd", 0))
        signals = tech.get("senales_activas", [])

        if score > 0.1:
            trend, t_emoji = "ALCISTA", "🟢"
        elif score < -0.1:
            trend, t_emoji = "BAJISTA", "🔴"
        else:
            trend, t_emoji = "NEUTRAL", "⚪"

        st.markdown(f"**Tendencia:** {t_emoji} {trend}")
        st.markdown(f"**Score:** {score:+.2f}")
        st.divider()

        st.markdown("**Qué está viendo:**")
        if rsi > 70:
            st.markdown(f"• RSI en {rsi:.0f} → sobrecomprado")
        elif rsi < 30:
            st.markdown(f"• RSI en {rsi:.0f} → sobrevendido")
        else:
            st.markdown(f"• RSI en {rsi:.0f} → zona neutral")

        if macd > 0:
            st.markdown("• MACD positivo → impulso alcista")
        elif macd < 0:
            st.markdown("• MACD negativo → impulso bajista")

        for s in (signals or [])[:2]:
            st.markdown(f"• {s}")

        st.divider()
        if score > 0.3:
            exp = "Impulso alcista fuerte. El precio tiene momentum."
        elif score > 0.1:
            exp = "Ligera inclinación alcista, sin señal contundente."
        elif score > -0.1:
            exp = "Sin dirección clara. Mejor esperar confirmación."
        elif score > -0.3:
            exp = "Ligera inclinación bajista. Precaución."
        else:
            exp = "Presión bajista fuerte. El precio tiende a bajar."
        st.caption(f"**En español:** {exp}")


def _render_pred_panel(pred):
    with st.container(border=True):
        st.subheader("🤖 Predicción LSTM")
        if "error" in pred:
            st.error(f"Error: {pred['error']}")
            return

        prob = float(pred.get("probabilidad_subida", 0.5))
        direccion = pred.get("direccion_esperada", "lateral")
        confianza = float(pred.get("confianza", 0))

        dir_map = {
            "alcista": ("ALCISTA", "🟢"),
            "bajista": ("BAJISTA", "🔴"),
            "lateral": ("LATERAL", "⚪"),
        }
        dir_label, dir_emoji = dir_map.get(direccion, ("?", "⚪"))

        st.markdown(f"**Dirección:** {dir_emoji} {dir_label}")
        st.markdown(f"**Probabilidad subida:** {prob:.0%}")
        st.divider()

        st.markdown("**Qué espera:**")
        movimiento = "sube" if prob > 0.5 else "baja"
        st.markdown(f"• Próxima hora: probablemente **{movimiento}** ({prob:.0%})")

        if confianza > 0.7:
            conf_label = "Alta"
        elif confianza > 0.4:
            conf_label = "Media"
        else:
            conf_label = "Baja"
        st.markdown(f"• Confianza del modelo: **{conf_label}** ({confianza:.0%})")

        st.divider()
        if direccion == "alcista" and confianza > 0.5:
            exp = "La red neuronal reconoce un patrón que históricamente precede subidas."
        elif direccion == "bajista" and confianza > 0.5:
            exp = "La red neuronal reconoce un patrón que históricamente precede caídas."
        elif confianza < 0.4:
            exp = "El modelo tiene poca certeza. Usa otros indicadores para decidir."
        else:
            exp = "El modelo no ve un patrón claro. Señal neutral."
        st.caption(f"**En español:** {exp}")


def _render_risk_panel(risk, df):
    with st.container(border=True):
        st.subheader("⚠️ Gestión de Riesgo")
        if "error" in risk:
            st.error(f"Error: {risk['error']}")
            return

        operar = bool(risk.get("operar", False))
        contratos = int(risk.get("tamano_posicion", 1))
        stop = float(risk.get("stop_loss", 0))
        take = float(risk.get("take_profit", 0))
        dd_hoy = float(risk.get("drawdown_hoy", 0))
        price = float(df["close"].iloc[-1]) if not df.empty else 0.0

        if operar:
            st.markdown("**Estado:** ✅ PUEDES OPERAR")
        else:
            st.markdown("**Estado:** 🚫 BLOQUEADO")
        st.divider()

        if price > 0 and stop > 0:
            risk_usd = abs(price - stop) / TICK_SIZE * TICK_VALUE * contratos
            reward_usd = abs(take - price) / TICK_SIZE * TICK_VALUE * contratos if take > 0 else 0.0
            ratio = reward_usd / risk_usd if risk_usd > 0 else 0.0

            st.markdown("**Si entras ahora:**")
            st.markdown(f"• Contratos: **{contratos} MNQ**")
            st.markdown(f"• Stop: **{stop:,.0f}** → pierdes ${risk_usd:,.0f}")
            st.markdown(f"• Take: **{take:,.0f}** → ganas ${reward_usd:,.0f}")
            st.markdown(f"• Ratio ganancia/riesgo: **{ratio:.1f}x**")

        st.divider()
        ops_hoy = _get_today_ops_count()
        st.markdown(f"• Pérdida acumulada hoy: **${dd_hoy:,.0f}**")
        st.markdown(f"• Operaciones hoy: **{ops_hoy}/3**")


def _render_signal_panel(sig):
    with st.container(border=True):
        st.subheader("🎯 Decisión Final")
        if "error" in sig:
            st.error(f"Error: {sig['error']}")
            return

        senal = sig.get("senal", "HOLD")
        confianza = float(sig.get("confianza", 0))
        votos = sig.get("votos", {})
        lider = sig.get("estrategia_lider")
        consenso = sig.get("consenso", 0)

        s_emoji = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⚪"}.get(senal, "⚪")
        st.markdown(f"**{s_emoji} {senal}** — Confianza: **{confianza:.0%}**")
        st.divider()

        if votos and isinstance(votos, dict):
            st.markdown("**Votación de estrategias:**")
            for nombre, v in votos.items():
                v_sig = v.get("signal", "HOLD")
                v_weight = float(v.get("weight", 0))
                v_emoji = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⚪"}.get(v_sig, "⚪")
                if nombre == lider:
                    prefix = "🏆"
                elif v_sig == "HOLD":
                    prefix = "~"
                else:
                    prefix = "✓"
                st.markdown(f"{prefix} **{nombre}** → {v_emoji} {v_sig} (peso {v_weight:.2f})")
            st.caption(f"Consenso: {consenso} estrategias activas")

        st.divider()
        if senal == "BUY":
            st.caption("**En español:** Las estrategias votan a favor de comprar. Momento alcista.")
        elif senal == "SELL":
            st.caption("**En español:** Las estrategias votan a favor de vender. Momento bajista.")
        else:
            st.caption("**En español:** Señales divididas. Mejor esperar confirmación.")


# ── Gráfico de precios ────────────────────────────────────────────────────────


def _render_chart(df):
    st.subheader("📉 NQ=F — Últimas 100 velas horarias + SMA20/50")
    if df.empty:
        st.warning("Sin datos de precio disponibles.")
        return

    chart_df = df.tail(100).copy()
    chart_df["SMA20"] = ta.sma(df["close"], length=20).reindex(chart_df.index)
    chart_df["SMA50"] = ta.sma(df["close"], length=50).reindex(chart_df.index)

    chart_df.index = pd.to_datetime(chart_df.index, utc=True)
    chart_df.index = chart_df.index.tz_convert("America/New_York")
    chart_df.index.name = "Datetime"
    chart_df = chart_df.reset_index()

    fig = go.Figure(
        data=[
            go.Candlestick(
                x=chart_df["Datetime"],
                open=chart_df["open"],
                high=chart_df["high"],
                low=chart_df["low"],
                close=chart_df["close"],
                name="NQ=F",
                increasing_line_color="#26a69a",
                decreasing_line_color="#ef5350",
            ),
            go.Scatter(
                x=chart_df["Datetime"],
                y=chart_df["SMA20"],
                line=dict(color="orange", width=1),
                name="SMA20",
            ),
            go.Scatter(
                x=chart_df["Datetime"],
                y=chart_df["SMA50"],
                line=dict(color="royalblue", width=1),
                name="SMA50",
            ),
        ]
    )

    try:
        with connect() as conn:
            sig_rows = conn.execute(
                "SELECT timestamp, output_json FROM agent_outputs "
                "WHERE agent_name='SignalAgent' ORDER BY timestamp DESC LIMIT 30"
            ).fetchall()
        for ts_str, out_str in sig_rows:
            out = json.loads(out_str)
            senal = out.get("senal", "HOLD")
            if senal == "HOLD":
                continue
            ts = pd.Timestamp(ts_str)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            ts = ts.tz_convert("America/New_York")
            dt_col = chart_df["Datetime"]
            if ts < dt_col.iloc[0] or ts > dt_col.iloc[-1]:
                continue
            row_idx = (dt_col - ts).abs().idxmin()
            bar_close = chart_df["close"].iloc[row_idx]
            color = "lime" if senal == "BUY" else "crimson"
            symbol = "triangle-up" if senal == "BUY" else "triangle-down"
            fig.add_trace(
                go.Scatter(
                    x=[chart_df["Datetime"].iloc[row_idx]],
                    y=[bar_close],
                    mode="markers",
                    marker=dict(
                        color=color, symbol=symbol, size=18, line=dict(width=1, color="white")
                    ),
                    name=senal,
                    showlegend=False,
                )
            )
    except Exception:
        pass

    fig.update_layout(
        xaxis_rangeslider_visible=True,
        xaxis_type="date",
        height=400,
        template="plotly_dark",
        margin=dict(l=10, r=10, t=20, b=10),
        legend=dict(orientation="h", y=1.05),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ── Main render ───────────────────────────────────────────────────────────────


def render_dashboard(df: pd.DataFrame, results: dict, learning_mode: bool = False):
    if learning_mode:
        st.info(
            "🎓 **Modo Aprendizaje activo** — Las operaciones se registran como simuladas y no afectan tus métricas reales."
        )

    _render_market_bar(df)
    _render_semaforo(results, df)

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        _render_tech_panel(results.get("tech", {}))
    with col2:
        _render_pred_panel(results.get("pred", {}))
    with col3:
        _render_risk_panel(results.get("risk", {}), df)
    with col4:
        _render_signal_panel(results.get("signal", {}))

    st.divider()
    _render_chart(df)
