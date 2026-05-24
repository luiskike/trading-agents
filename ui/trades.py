import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import json
import pandas as pd
import streamlit as st
from datetime import datetime

from data.db import connect

TICK_SIZE  = 0.25   # NQ/MNQ: 0.25 puntos por tick
TICK_VALUE = 0.50   # MNQ: $0.50 por tick por contrato


def _calc_pnl(direccion: str, entrada: float, salida: float, tamano: int) -> float:
    diff = salida - entrada
    if direccion == "SELL":
        diff = -diff
    return round((diff / TICK_SIZE) * TICK_VALUE * tamano, 2)


def _get_active_trade():
    with connect() as conn:
        return conn.execute(
            "SELECT id, fecha_apertura, direccion, precio_entrada, tamano, stop, take "
            "FROM trades WHERE fecha_cierre IS NULL ORDER BY fecha_apertura DESC LIMIT 1"
        ).fetchone()


def _get_last_price() -> float:
    with connect() as conn:
        row = conn.execute(
            "SELECT close FROM market_data WHERE interval='1h' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    return float(row[0]) if row else 29000.0


def _get_history(n: int = 10):
    with connect() as conn:
        return conn.execute(
            "SELECT fecha_apertura, fecha_cierre, direccion, precio_entrada, "
            "precio_salida, tamano, pnl, motivo_cierre "
            "FROM trades WHERE fecha_cierre IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT ?", (n,)
        ).fetchall()


# ── Main render ───────────────────────────────────────────────────────────────

def render_trades(risk_out: dict, signal_out: dict):
    precio_actual  = _get_last_price()
    tamano_default = int(risk_out.get("tamano_posicion", 1))
    stop_default   = float(risk_out.get("stop_loss",  precio_actual - 200))
    take_default   = float(risk_out.get("take_profit", precio_actual + 300))
    senal_default  = signal_out.get("senal", "HOLD")

    active = _get_active_trade()

    # ── Operación abierta ─────────────────────────────────────────────────
    if active:
        trade_id, fecha_ap, direccion, precio_entrada, tamano, stop, take = active
        st.subheader(f"🔴 Operación abierta — {direccion}")

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Abierta",    (fecha_ap or "—")[:16])
        c2.metric("Dirección",  direccion)
        c3.metric("Entrada",    f"{precio_entrada:,.2f}")
        c4.metric("Contratos",  tamano)
        c1.metric("Stop loss",  f"{stop:,.2f}" if stop else "—")
        c2.metric("Take profit",f"{take:,.2f}" if take else "—")

        # PnL flotante estimado con precio actual
        pnl_float = _calc_pnl(direccion, precio_entrada, precio_actual, tamano)
        if pnl_float >= 0:
            st.success(f"PnL flotante estimado: **${pnl_float:+,.2f}**  (precio actual {precio_actual:,.2f})")
        else:
            st.error(f"PnL flotante estimado: **${pnl_float:+,.2f}**  (precio actual {precio_actual:,.2f})")

        st.divider()
        st.subheader("Cerrar operación")
        with st.form("form_cierre"):
            col_a, col_b = st.columns(2)
            with col_a:
                precio_salida = st.number_input(
                    "Precio de salida", min_value=1.0,
                    value=float(precio_actual), step=0.25,
                )
            with col_b:
                motivo = st.selectbox("Motivo de cierre", ["Manual", "Stop", "Take"])
            cerrar = st.form_submit_button("🔒 Cerrar Operación", type="primary",
                                           use_container_width=True)
            if cerrar:
                pnl = _calc_pnl(direccion, precio_entrada, precio_salida, tamano)
                with connect() as conn:
                    conn.execute(
                        "UPDATE trades SET fecha_cierre=?, precio_salida=?, "
                        "motivo_cierre=?, pnl=? WHERE id=?",
                        (datetime.now().isoformat(), precio_salida, motivo, pnl, trade_id),
                    )
                if pnl >= 0:
                    st.success(f"✅ Operación cerrada. PnL: **${pnl:+,.2f}**")
                else:
                    st.error(f"❌ Operación cerrada. PnL: **${pnl:+,.2f}**")
                st.rerun()

    else:
        # ── Abrir operación ───────────────────────────────────────────────
        st.subheader("📋 Registrar nueva operación")

        if senal_default == "BUY":
            st.success(f"SignalAgent sugiere: **{senal_default}**")
        elif senal_default == "SELL":
            st.error(f"SignalAgent sugiere: **{senal_default}**")
        else:
            st.info(f"SignalAgent sugiere: **{senal_default}**")

        with st.form("form_apertura"):
            col_a, col_b = st.columns(2)
            with col_a:
                dir_idx  = 0 if senal_default in ("BUY", "HOLD") else 1
                direccion = st.selectbox("Dirección", ["BUY", "SELL"], index=dir_idx)
                precio_entrada = st.number_input(
                    "Precio de entrada", min_value=1.0,
                    value=float(precio_actual), step=0.25,
                )
                tamano = st.number_input(
                    "Contratos (MNQ)", min_value=1, max_value=50,
                    value=tamano_default, step=1,
                )
            with col_b:
                stop = st.number_input(
                    "Stop loss",   min_value=1.0, value=float(stop_default), step=0.25,
                )
                take = st.number_input(
                    "Take profit", min_value=1.0, value=float(take_default), step=0.25,
                )
                riesgo_usd = abs(precio_entrada - stop) / TICK_SIZE * TICK_VALUE * tamano
                st.metric("Riesgo en USD", f"${riesgo_usd:,.2f}")

            abrir = st.form_submit_button("🚀 Abrir Operación", type="primary",
                                          use_container_width=True)
            if abrir:
                snapshot_data = json.dumps({
                    "risk": risk_out, "signal": signal_out,
                    "timestamp": datetime.now().isoformat(),
                })
                with connect() as conn:
                    cur = conn.execute(
                        "INSERT INTO agent_snapshots (timestamp, outputs_json) VALUES (?, ?)",
                        (datetime.now().isoformat(), snapshot_data),
                    )
                    snap_id = cur.lastrowid
                    conn.execute(
                        "INSERT INTO trades (fecha_apertura, direccion, precio_entrada, "
                        "tamano, stop, take, snapshot_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (datetime.now().isoformat(), direccion, precio_entrada,
                         tamano, stop, take, snap_id),
                    )
                st.success(f"✅ Operación {direccion} abierta a {precio_entrada:,.2f}")
                st.rerun()

    # ── Historial ─────────────────────────────────────────────────────────
    st.divider()
    st.subheader("📜 Últimas 10 operaciones cerradas")
    rows = _get_history(10)
    if not rows:
        st.info("No hay operaciones cerradas. Registra y cierra una para verla aquí.")
        return

    df_h = pd.DataFrame(rows, columns=[
        "Apertura", "Cierre", "Dir.", "Entrada", "Salida", "Contratos", "PnL ($)", "Motivo",
    ])
    df_h["Apertura"] = df_h["Apertura"].apply(lambda x: (x or "")[:16])
    df_h["Cierre"]   = df_h["Cierre"].apply(lambda x: (x or "")[:16])
    df_h["Entrada"]  = df_h["Entrada"].apply(lambda x: f"{x:,.2f}" if x else "—")
    df_h["Salida"]   = df_h["Salida"].apply(lambda x: f"{x:,.2f}" if x else "—")
    df_h["PnL ($)"]  = df_h["PnL ($)"].apply(lambda x: f"${x:+,.2f}" if x is not None else "—")
    st.dataframe(df_h, use_container_width=True, hide_index=True)
