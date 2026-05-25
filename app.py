import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

import time
import streamlit as st
from datetime import datetime

from data.yfinance_loader import cargar_dataframe
from agents.technical_agent import TechnicalAgent
from agents.prediction_agent import PredictionAgent
from agents.risk_agent import RiskAgent
from agents.signal_agent import SignalAgent
from ui.panels import render_dashboard
from ui.trades import render_trades
from ui.metrics import render_metrics

# ── Page config (debe ir primero) ─────────────────────────────────────────────
st.set_page_config(
    layout="wide",
    page_title="Trading Agents NQ",
    page_icon="📈",
)

# ── Agentes cargados una sola vez (LSTM no se recarga en cada rerun) ──────────
@st.cache_resource
def get_agents():
    return {
        "tech":   TechnicalAgent(),
        "pred":   PredictionAgent(),
        "risk":   RiskAgent(),
        "signal": SignalAgent(),
    }


def run_agents(df):
    agents = get_agents()
    results = {}
    for key, agent in [
        ("tech",   agents["tech"]),
        ("pred",   agents["pred"]),
        ("risk",   agents["risk"]),
    ]:
        try:
            results[key] = agent.analizar(df)
        except Exception as exc:
            results[key] = {"error": str(exc)}
    try:
        results["signal"] = agents["signal"].analizar(df)
    except Exception as exc:
        results["signal"] = {"error": str(exc)}
    return results


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("⚙️ Configuración")
    st.divider()

    interval = st.selectbox(
        "Actualización automática",
        options=[60, 120, 300],
        format_func=lambda x: f"Cada {x} s",
    )
    capital = st.number_input(
        "Capital ($)", min_value=1_000, max_value=1_000_000,
        value=10_000, step=1_000,
    )
    drawdown_limit = st.slider(
        "Límite drawdown diario (%)", min_value=1, max_value=5, value=3,
    )

    st.divider()
    manual_refresh = st.button("🔄 Actualizar ahora", use_container_width=True)

    if "last_update" not in st.session_state:
        st.session_state.last_update = "—"
    st.caption(f"Última actualización: **{st.session_state.last_update}**")
    st.caption("_La UI se congela durante la pausa de actualización automatica. "
               "Usa el boton de arriba para refrescar manualmente._")


# ── Header ────────────────────────────────────────────────────────────────────
col_h1, col_h2 = st.columns([4, 1])
with col_h1:
    st.title("📈 Trading Agents NQ — Dashboard")
with col_h2:
    weekday = datetime.now().weekday()   # 0=lun, 6=dom
    if weekday < 5:
        st.success("🟢 Semana activa")
    else:
        st.warning("🔴 Fin de semana")

st.divider()

# ── Cargar datos y ejecutar agentes ───────────────────────────────────────────
with st.spinner("Ejecutando agentes..."):
    df = cargar_dataframe(400, interval="1h")
    results = run_agents(df)
    st.session_state.last_update = datetime.now().strftime("%H:%M:%S")

# ── Tabs principales ──────────────────────────────────────────────────────────
tab_dash, tab_ops, tab_met = st.tabs([
    "📊 Dashboard",
    "📝 Operaciones",
    "📈 Métricas",
])

with tab_dash:
    render_dashboard(df, results)

with tab_ops:
    render_trades(
        results.get("risk", {}),
        results.get("signal", {}),
    )

with tab_met:
    render_metrics()

# ── Auto-refresh ──────────────────────────────────────────────────────────────
# Pausa N segundos y luego hace rerun del script completo.
# Durante la pausa los widgets están congelados; usar el botón manual para
# refrescos inmediatos (el click se ejecuta al terminar la pausa actual).
time.sleep(interval)
st.rerun()
