import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data.db import connect


def _get_closed_trades():
    with connect() as conn:
        rows = conn.execute(
            "SELECT fecha_apertura, fecha_cierre, direccion, "
            "precio_entrada, precio_salida, tamano, pnl, motivo_cierre "
            "FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_cierre ASC"
        ).fetchall()
    return rows


def render_metrics():
    rows = _get_closed_trades()

    if not rows:
        st.info(
            "Aún no hay operaciones cerradas. "
            "Las métricas de rendimiento aparecerán aquí una vez que registres "
            "y cierres operaciones en la pestaña 📝 Operaciones."
        )
        return

    df = pd.DataFrame(rows, columns=[
        "fecha_apertura", "fecha_cierre", "direccion",
        "precio_entrada", "precio_salida", "tamano", "pnl", "motivo_cierre",
    ])
    df["fecha_cierre"] = pd.to_datetime(df["fecha_cierre"])
    df["pnl"] = pd.to_numeric(df["pnl"], errors="coerce").fillna(0.0)

    # ── Métricas base ─────────────────────────────────────────────────────
    total_ops   = len(df)
    wins        = df[df["pnl"] > 0]
    losses      = df[df["pnl"] < 0]
    win_rate    = len(wins) / total_ops * 100

    sum_wins    = wins["pnl"].sum()
    sum_losses  = abs(losses["pnl"].sum())
    pf          = (sum_wins / sum_losses) if sum_losses > 0 else float("inf")

    pnl_total   = df["pnl"].sum()
    cum_pnl     = df["pnl"].cumsum()
    running_max = cum_pnl.cummax()
    max_dd      = float((running_max - cum_pnl).max())

    # Rachas
    max_win_streak = max_loss_streak = cur = 0
    for pnl_val in df["pnl"]:
        if pnl_val > 0:
            cur = cur + 1 if cur > 0 else 1
            max_win_streak = max(max_win_streak, cur)
        else:
            cur = cur - 1 if cur < 0 else -1
            max_loss_streak = max(max_loss_streak, abs(cur))

    # ── KPIs ──────────────────────────────────────────────────────────────
    st.subheader("📊 Resumen de rendimiento")
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Total ops",       total_ops)
    k2.metric("Win rate",        f"{win_rate:.1f}%")
    k3.metric("Profit factor",   f"{pf:.2f}" if pf != float("inf") else "∞")
    k4.metric("PnL acumulado",   f"${pnl_total:+,.2f}")
    k5.metric("Drawdown máx.",   f"${max_dd:,.2f}")
    k6.metric("Racha win/loss",  f"{max_win_streak}W / {max_loss_streak}L")

    st.divider()

    # ── Equity curve ──────────────────────────────────────────────────────
    st.subheader("📈 Equity curve")
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df["fecha_cierre"],
        y=cum_pnl,
        mode="lines+markers",
        line=dict(color="royalblue", width=2),
        marker=dict(
            color=["limegreen" if p > 0 else "crimson" for p in df["pnl"]],
            size=9,
        ),
        name="PnL acumulado",
        fill="tozeroy",
        fillcolor="rgba(65,105,225,0.15)",
    ))
    fig.update_layout(
        height=340,
        template="plotly_dark",
        xaxis_title="Fecha cierre",
        yaxis_title="PnL acumulado ($)",
        margin=dict(l=10, r=10, t=20, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)

    st.divider()

    # ── Tabla completa ────────────────────────────────────────────────────
    st.subheader("📋 Historial completo de operaciones")
    display = df.copy()
    display["Resultado"]  = display["pnl"].apply(lambda x: "✅ Win" if x > 0 else "❌ Loss")
    display["PnL ($)"]    = display["pnl"].apply(lambda x: f"${x:+,.2f}")
    display["Entrada"]    = display["precio_entrada"].apply(lambda x: f"{x:,.2f}" if x else "—")
    display["Salida"]     = display["precio_salida"].apply(
                                lambda x: f"{x:,.2f}" if x is not None else "—")
    display["Apertura"]   = display["fecha_apertura"].apply(lambda x: (x or "")[:16])
    display["Cierre"]     = display["fecha_cierre"].dt.strftime("%Y-%m-%d %H:%M")

    st.dataframe(
        display[[
            "Apertura", "Cierre", "direccion", "Entrada", "Salida",
            "tamano", "PnL ($)", "Resultado", "motivo_cierre",
        ]].rename(columns={
            "direccion":    "Dir.",
            "tamano":       "Contratos",
            "motivo_cierre":"Motivo",
        }),
        use_container_width=True,
        hide_index=True,
    )
