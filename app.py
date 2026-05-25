import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

import time
import pytz
import streamlit as st
from datetime import datetime

from data.db import connect, crear_tablas, obtener_ultima_actividad
from data.yfinance_loader import cargar_dataframe
from agents.technical_agent import TechnicalAgent
from agents.prediction_agent import PredictionAgent
from agents.risk_agent import RiskAgent
from agents.signal_agent import SignalAgent
from ui.panels import render_dashboard
from ui.trades import render_trades
from ui.metrics import render_metrics

# ── Schema migration (runs once per session, idempotent) ──────────────────────
crear_tablas()

# ── Page config (debe ir primero) ─────────────────────────────────────────────
st.set_page_config(
    layout="wide",
    page_title="Trading Agents NQ",
    page_icon="📈",
)

# ── Agentes cargados una sola vez ─────────────────────────────────────────────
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


def _get_today_stats():
    today = datetime.now().strftime("%Y-%m-%d")
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(pnl), 0.0), "
            "COALESCE(SUM(CASE WHEN pnl < 0 THEN pnl ELSE 0 END), 0.0) "
            "FROM trades WHERE fecha_apertura LIKE ? AND fecha_cierre IS NOT NULL "
            "AND (simulado IS NULL OR simulado = 0)",
            (today + "%",)
        ).fetchone()
    return int(row[0] or 0), float(row[1] or 0.0), float(row[2] or 0.0)


# ── Sidebar ───────────────────────────────────────────────────────────────────
def _motor_status():
    """Retorna (activo: bool, texto: str) según la última entrada de activity_log."""
    try:
        row = obtener_ultima_actividad()
        if not row:
            return False, "Sin actividad registrada"
        ts_str, tipo, agente, mensaje = row
        from datetime import timezone
        ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        ahora = datetime.now(timezone.utc)
        segundos = (ahora - ts).total_seconds()
        if segundos < 150:
            return True, f"última vela: hace {int(segundos)}s"
        return False, f"última actividad hace {int(segundos // 60)} min"
    except Exception:
        return False, "No disponible"


with st.sidebar:
    st.title("⚙️ Configuración")

    # Estado del motor ATLAS
    motor_activo, motor_texto = _motor_status()
    if motor_activo:
        st.success(f"🟢 ATLAS activo ({motor_texto})")
    else:
        st.error(f"🔴 ATLAS inactivo — iniciar con:\n`python core/atlas_runner.py`")
        if motor_texto != "Sin actividad registrada":
            st.caption(motor_texto)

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

    # Mejora 8: Modo Aprendizaje
    learning_mode = st.toggle(
        "🎓 Modo Aprendizaje",
        value=False,
        help="Las operaciones se simulan y no afectan las métricas reales. Ideal para practicar.",
    )
    if learning_mode:
        st.caption(":blue[Modo activo: las operaciones son simuladas.]")
    else:
        st.caption(":gray[Modo operación real activo.]")

    st.divider()
    manual_refresh = st.button("🔄 Actualizar ahora", use_container_width=True)

    if "last_update" not in st.session_state:
        st.session_state.last_update = "—"
    st.caption(f"Última actualización: **{st.session_state.last_update}**")
    st.caption("_La UI se congela durante la pausa de actualización automática. "
               "Usa el botón de arriba para refrescar manualmente._")


# ── Header ────────────────────────────────────────────────────────────────────
col_h1, col_h2 = st.columns([4, 1])
with col_h1:
    st.title("📈 Trading Agents NQ — Dashboard")
with col_h2:
    weekday = datetime.now().weekday()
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

# ── Mejora 5: Detección de cambio de señal y alertas ─────────────────────────
if "prev_signal" not in st.session_state:
    st.session_state.prev_signal = None
if "alert_log" not in st.session_state:
    st.session_state.alert_log = []

current_signal = results.get("signal", {}).get("senal", "HOLD")
if (st.session_state.prev_signal is not None
        and current_signal != st.session_state.prev_signal):
    EASTERN = pytz.timezone("America/New_York")
    hora_ny = datetime.now(EASTERN).strftime("%I:%M%p")
    conf    = results.get("signal", {}).get("confianza", 0)
    if current_signal in ("BUY", "SELL"):
        msg = f"{hora_ny} — Nueva señal: {current_signal} con {conf:.0%} confianza"
        st.balloons()
    else:
        msg = f"{hora_ny} — Señal cancelada: volvió a HOLD"
    st.session_state.alert_log.insert(0, msg)
    st.session_state.alert_log = st.session_state.alert_log[:5]
st.session_state.prev_signal = current_signal

# ── Mejora 4: Progreso del día en sidebar ─────────────────────────────────────
MAX_OPS      = 3
ops_hoy, pnl_hoy, perdidas_hoy = _get_today_stats()
max_loss_usd = capital * drawdown_limit / 100

with st.sidebar:
    st.divider()
    st.markdown("**📊 Progreso del día:**")

    ops_ratio  = min(ops_hoy / MAX_OPS, 1.0)
    loss_ratio = min(abs(perdidas_hoy) / max_loss_usd, 1.0) if max_loss_usd > 0 else 0.0

    st.progress(ops_ratio,
                text=f"Operaciones: {ops_hoy}/{MAX_OPS} máximo")
    if ops_hoy >= MAX_OPS:
        st.warning("Has alcanzado el máximo de operaciones por hoy. Descansa y vuelve mañana.")

    st.progress(loss_ratio,
                text=f"Pérdida: ${abs(perdidas_hoy):,.0f} / ${max_loss_usd:,.0f} límite")
    if loss_ratio >= 0.8 and abs(perdidas_hoy) > 0:
        st.warning(f"⚠️ Llevas ${abs(perdidas_hoy):,.0f} de pérdida. Solo quedan ${max_loss_usd - abs(perdidas_hoy):,.0f}.")

    st.metric("PnL del día", f"${pnl_hoy:+,.2f}")

    # Alert log
    if st.session_state.alert_log:
        st.divider()
        st.markdown("**📢 Últimas alertas:**")
        for alert in st.session_state.alert_log:
            st.caption(alert)

# ── Tabs principales ──────────────────────────────────────────────────────────
tab_dash, tab_ops, tab_met = st.tabs([
    "📊 Dashboard",
    "📝 Operaciones",
    "📈 Métricas",
])

with tab_dash:
    render_dashboard(df, results, learning_mode=learning_mode)

with tab_ops:
    render_trades(
        results.get("risk", {}),
        results.get("signal", {}),
        learning_mode=learning_mode,
    )

with tab_met:
    render_metrics()

# ── Auto-refresh ──────────────────────────────────────────────────────────────
time.sleep(interval)
st.rerun()
