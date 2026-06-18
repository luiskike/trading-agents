import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

import time
import pytz
import streamlit as st
from datetime import datetime, timezone

from data.db import connect, crear_tablas, obtener_ultima_actividad, leer_heartbeat
from data.yfinance_loader import cargar_dataframe
from agents.technical_agent import TechnicalAgent
from agents.prediction_agent import PredictionAgent
from agents.risk_agent import RiskAgent
from agents.signal_agent import SignalAgent
from ui.panels import render_dashboard
from ui.trades import render_trades
from ui.metrics import render_metrics
from ui.mission_control import render_mission_control
from ui.config_panel import render_config_panel
from ui.atlas_profesor import render_atlas_profesor
from ui.profesor_vivo import render_profesor_vivo
from ui.reports_panel import render_reports_panel

# ── Schema migration (runs once per session, idempotent) ──────────────────────
crear_tablas()

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    layout="wide",
    page_title="ATLAS — Trading NQ",
    page_icon="🎯",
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


def _motor_status():
    try:
        hb = leer_heartbeat()
        if hb is None:
            return "inactivo", None
        ultimo = hb["ultimo_ciclo"]
        ahora = datetime.now()
        segundos = int((ahora - ultimo).total_seconds())
        if segundos < 120:
            return "activo", hb
        return "pausado", hb
    except Exception as e:
        print(f"Heartbeat error: {e}")
        return "inactivo", None


# ── Cargar configuración de intervalo ─────────────────────────────────────────
def _intervalo_config() -> int:
    try:
        import yaml
        with open(Path(__file__).parent / "config.yaml") as f:
            cfg = yaml.safe_load(f)
        return int(cfg.get("sistema", {}).get("intervalo_actualizacion", 60))
    except Exception:
        return 60


def _leer_modo_aprendizaje() -> bool:
    try:
        import yaml
        with open(Path(__file__).parent / "config.yaml") as f:
            cfg = yaml.safe_load(f)
        return bool(cfg.get("sistema", {}).get("modo_aprendizaje", False))
    except Exception:
        return False


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("🎯 ATLAS")

    # Estado del motor ATLAS via heartbeat
    motor_estado, hb = _motor_status()
    if motor_estado == "activo" and hb:
        ts = hb["ultimo_ciclo"]
        segs = int((datetime.now() - ts).total_seconds())
        precio = hb.get("ultimo_precio") or 0.0
        st.success(
            f"🟢 ATLAS activo | "
            f"Última vela: hace {segs}s | "
            f"NQ: {precio:,.2f}"
        )
        st.caption(f"Ciclos: {hb.get('ciclos_completados', 0)}")
    elif motor_estado == "pausado" and hb:
        ts = hb["ultimo_ciclo"]
        mins = int((datetime.now() - ts).total_seconds()) // 60
        st.warning(f"🟡 ATLAS pausado | Último ciclo: hace {mins}m")
        st.caption("`python core/atlas_runner.py`")
    else:
        st.error("🔴 ATLAS inactivo")
        st.caption("`python core/atlas_runner.py`")

    st.divider()

    interval = st.selectbox(
        "Actualización automática",
        options=[30, 60, 120, 300],
        index=1,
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

    learning_mode = st.toggle(
        "🎓 Modo Aprendizaje",
        value=_leer_modo_aprendizaje(),
        help="Las operaciones se simulan y no afectan las métricas reales.",
    )
    if learning_mode:
        st.caption(":blue[Modo activo: operaciones simuladas.]")
    else:
        st.caption(":gray[Modo operación real activo.]")

    st.divider()
    manual_refresh = st.button("🔄 Actualizar ahora", use_container_width=True)

    if "last_update" not in st.session_state:
        st.session_state.last_update = "—"
    st.caption(f"Última actualización: **{st.session_state.last_update}**")

# ── Header ────────────────────────────────────────────────────────────────────
col_h1, col_h2 = st.columns([4, 1])
with col_h1:
    st.title("🎯 ATLAS — Trading NQ")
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
    now_utc = datetime.now(timezone.utc)
    usar_1m = False
    antiguedad_min = None
    if df.empty:
        usar_1m = True
    else:
        ultima_1h_dt = df.index[-1].to_pydatetime()
        antiguedad_min = (now_utc - ultima_1h_dt).total_seconds() / 60
        if df.index[-1].date() < now_utc.date() or antiguedad_min > 50:
            usar_1m = True
    if usar_1m:
        df_1m = cargar_dataframe(400, interval="1m")
        if len(df_1m) >= 60:
            df = df_1m
    results = run_agents(df)
    st.session_state.last_update = datetime.now().strftime("%H:%M:%S")

# ── Detección de cambio de señal ──────────────────────────────────────────────
if "prev_signal" not in st.session_state:
    st.session_state.prev_signal = None
if "alert_log" not in st.session_state:
    st.session_state.alert_log = []

EASTERN = pytz.timezone("America/New_York")
current_signal = results.get("signal", {}).get("senal", "HOLD")
if (st.session_state.prev_signal is not None
        and current_signal != st.session_state.prev_signal):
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

# ── Progreso del día en sidebar ───────────────────────────────────────────────
MAX_OPS      = 3
ops_hoy, pnl_hoy, perdidas_hoy = _get_today_stats()
max_loss_usd = capital * drawdown_limit / 100

with st.sidebar:
    st.divider()
    st.markdown("**📊 Progreso del día:**")

    ops_ratio  = min(ops_hoy / MAX_OPS, 1.0)
    loss_ratio = min(abs(perdidas_hoy) / max_loss_usd, 1.0) if max_loss_usd > 0 else 0.0

    st.progress(ops_ratio, text=f"Operaciones: {ops_hoy}/{MAX_OPS}")
    if ops_hoy >= MAX_OPS:
        st.warning("Máximo de operaciones alcanzado.")

    st.progress(loss_ratio, text=f"Pérdida: ${abs(perdidas_hoy):,.0f} / ${max_loss_usd:,.0f}")
    if loss_ratio >= 0.8 and abs(perdidas_hoy) > 0:
        st.warning(f"⚠️ ${abs(perdidas_hoy):,.0f} de pérdida.")

    st.metric("PnL del día", f"${pnl_hoy:+,.2f}")

    if st.session_state.alert_log:
        st.divider()
        st.markdown("**📢 Últimas alertas:**")
        for alert in st.session_state.alert_log:
            st.caption(alert)

# ── 6 Pestañas principales ────────────────────────────────────────────────────
tab_mc, tab_ops, tab_met, tab_live, tab_prof, tab_rep, tab_cfg = st.tabs([
    "🎯 Mission Control",
    "📝 Mis Operaciones",
    "📈 Métricas",
    "🎓 Profesor en vivo",
    "📚 ATLAS Profesor",
    "📋 Reportes",
    "⚙️ Configuración",
])

with tab_mc:
    render_mission_control(results.get("signal", {}))

with tab_ops:
    render_trades(
        results.get("risk", {}),
        results.get("signal", {}),
        learning_mode=learning_mode,
    )

with tab_met:
    render_metrics()

with tab_live:
    render_profesor_vivo()

with tab_prof:
    render_atlas_profesor()

with tab_rep:
    render_reports_panel()

with tab_cfg:
    render_config_panel()

# ── Auto-refresh ──────────────────────────────────────────────────────────────
time.sleep(interval)
st.rerun()
