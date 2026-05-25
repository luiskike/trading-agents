import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import json
import pandas as pd
import pandas_ta as ta
import plotly.graph_objects as go
import streamlit as st

from data.db import connect


# ── Helpers ───────────────────────────────────────────────────────────────────

def _score_color(score: float) -> str:
    if score > 0.1:
        return "limegreen"
    if score < -0.1:
        return "crimson"
    return "gray"


def _signal_badge(senal: str):
    if senal == "BUY":
        st.success(f"## {senal}")
    elif senal == "SELL":
        st.error(f"## {senal}")
    else:
        st.info(f"## {senal}")


# ── Main render ───────────────────────────────────────────────────────────────

def render_dashboard(df: pd.DataFrame, results: dict):
    # ── 4 agent panels ────────────────────────────────────────────────────
    col1, col2, col3, col4 = st.columns(4)

    # --- TechnicalAgent ---
    with col1:
        with st.container(border=True):
            st.subheader("🔍 Análisis Técnico")
            tech = results.get("tech", {})
            if "error" in tech:
                st.error(f"Error: {tech['error']}")
            else:
                score = float(tech.get("score", 0))
                color = _score_color(score)
                st.markdown(
                    f'<p style="font-size:2rem;font-weight:bold;color:{color}">Score {score:+.2f}</p>',
                    unsafe_allow_html=True,
                )
                senales = tech.get("senales_activas", [])
                if senales:
                    for s in senales:
                        st.markdown(f"• {s}")
                else:
                    st.caption("Sin señales activas")
                st.metric("RSI 14", f"{tech.get('rsi', 0):.1f}")
                st.metric("MACD", f"{tech.get('macd', 0):.1f}")
                st.caption(f"Precio: {tech.get('precio_actual', 0):,.2f}")

    # --- PredictionAgent ---
    with col2:
        with st.container(border=True):
            st.subheader("🤖 Predicción LSTM")
            pred = results.get("pred", {})
            if "error" in pred:
                st.error(f"Error: {pred['error']}")
            else:
                prob = float(pred.get("probabilidad_subida", 0.5))
                direccion = pred.get("direccion_esperada", "lateral")
                emoji = {"alcista": "🟢", "bajista": "🔴", "lateral": "⚪"}.get(direccion, "⚪")
                st.metric("Prob. subida", f"{prob:.1%}")
                st.markdown(f"**Dirección:** {emoji} {direccion.capitalize()}")
                confianza = float(pred.get("confianza", 0))
                st.progress(confianza, text=f"Confianza: {confianza:.1%}")
                st.caption(pred.get("explicacion", ""))

    # --- RiskAgent ---
    with col3:
        with st.container(border=True):
            st.subheader("⚠️ Gestión de Riesgo")
            risk = results.get("risk", {})
            if "error" in risk:
                st.error(f"Error: {risk['error']}")
            else:
                if risk.get("operar", False):
                    st.success("✅ OPERAR")
                else:
                    st.error("🚫 BLOQUEADO")
                st.metric("Contratos MNQ", risk.get("tamano_posicion", 0))
                st.metric("Stop loss", f"{risk.get('stop_loss', 0):,.2f}")
                st.metric("Take profit", f"{risk.get('take_profit', 0):,.2f}")
                st.metric("ATR (14)", f"{risk.get('atr', 0):.1f} pts")
                dd = float(risk.get("drawdown_hoy", 0))
                st.metric("Drawdown hoy", f"${dd:,.2f}")

    # --- SignalAgent ---
    with col4:
        with st.container(border=True):
            st.subheader("🎯 Señal Final")
            sig = results.get("signal", {})
            if "error" in sig:
                st.error(f"Error: {sig['error']}")
            else:
                senal = sig.get("senal", "HOLD")
                _signal_badge(senal)
                confianza = float(sig.get("confianza", 0))
                st.metric("Confianza", f"{confianza:.1%}")
                st.caption(sig.get("explicacion", ""))
                if sig.get("riesgo_aprobado"):
                    st.caption("✅ Riesgo aprobado")
                else:
                    st.caption("🚫 Riesgo no aprobado")

                # ── Votos de estrategias ──────────────────────────────
                votos = sig.get("votos", {})
                if votos and isinstance(votos, dict) and "error" not in votos:
                    st.divider()
                    consenso        = sig.get("consenso", 0)
                    lider           = sig.get("estrategia_lider")
                    st.caption(f"**Consenso:** {consenso}/5 estrategias")

                    rows = []
                    for nombre, v in votos.items():
                        emoji = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⚪"}.get(
                            v.get("signal", "HOLD"), "⚪"
                        )
                        es_lider = " ⭐" if nombre == lider else ""
                        rows.append({
                            "Estrategia": nombre + es_lider,
                            "Voto":       emoji + " " + v.get("signal", "?"),
                            "Peso":       f"{v.get('weight', 0):.2f}",
                            "Conf.":      f"{v.get('confidence', 0):.0%}",
                        })
                    if rows:
                        st.dataframe(
                            rows,
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "Estrategia": st.column_config.TextColumn(width="medium"),
                                "Voto":       st.column_config.TextColumn(width="small"),
                                "Peso":       st.column_config.TextColumn(width="small"),
                                "Conf.":      st.column_config.TextColumn(width="small"),
                            },
                        )

    st.divider()

    # ── Plotly price chart ────────────────────────────────────────────────
    st.subheader("📉 NQ=F — Últimas 100 velas horarias + SMA20/50")
    if df.empty:
        st.warning("Sin datos de precio disponibles.")
        return

    chart_df = df.tail(100).copy()
    chart_df["SMA20"] = ta.sma(df["close"], length=20).reindex(chart_df.index)
    chart_df["SMA50"] = ta.sma(df["close"], length=50).reindex(chart_df.index)

    # Normalizar índice a datetime con zona horaria para que Plotly muestre fechas legibles
    chart_df.index = pd.to_datetime(chart_df.index, utc=True)
    chart_df.index = chart_df.index.tz_convert("America/New_York")
    chart_df.index.name = "Datetime"
    chart_df = chart_df.reset_index()

    fig = go.Figure(data=[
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
            line=dict(color="blue", width=1),
            name="SMA50",
        ),
    ])

    # Signal markers from SQLite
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
            fig.add_trace(go.Scatter(
                x=[chart_df["Datetime"].iloc[row_idx]], y=[bar_close],
                mode="markers",
                marker=dict(color=color, symbol=symbol, size=18,
                            line=dict(width=1, color="white")),
                name=senal, showlegend=False,
            ))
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
