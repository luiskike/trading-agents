import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import json
from datetime import datetime

import pandas as pd
import streamlit as st

from data.db import connect

TICK_SIZE = 0.25  # NQ/MNQ: 0.25 puntos por tick
TICK_VALUE = 0.50  # MNQ: $0.50 por tick por contrato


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
            "SELECT close FROM market_data WHERE interval='1h' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    return float(row[0]) if row else 29000.0


def _get_history(n: int = 10):
    with connect() as conn:
        return conn.execute(
            "SELECT fecha_apertura, fecha_cierre, direccion, precio_entrada, "
            "precio_salida, tamano, pnl, motivo_cierre, COALESCE(simulado, 0), "
            "COALESCE(estrategia_principal, '—'), COALESCE(contexto_mercado, '') "
            "FROM trades WHERE fecha_cierre IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT ?",
            (n,),
        ).fetchall()


def _get_today_summary():
    today = datetime.now().strftime("%Y-%m-%d")
    with connect() as conn:
        rows = conn.execute(
            "SELECT pnl FROM trades "
            "WHERE fecha_apertura LIKE ? AND fecha_cierre IS NOT NULL "
            "AND (simulado IS NULL OR simulado = 0)",
            (today + "%",),
        ).fetchall()
    if not rows:
        return 0, 0, 0, 0.0, None, None
    pnls = [r[0] or 0 for r in rows]
    total = len(pnls)
    wins = sum(1 for p in pnls if p > 0)
    losses = sum(1 for p in pnls if p < 0)
    return total, wins, losses, sum(pnls), max(pnls), min(pnls)


def _render_today_summary():
    total, wins, losses, pnl_total, best, worst = _get_today_summary()
    with st.container(border=True):
        st.markdown("**Resumen del día** (operaciones reales)")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Operaciones", total)
        c2.metric("Ganadoras", wins)
        c3.metric("Perdedoras", losses)
        c4.metric("PnL del día", f"${pnl_total:+,.2f}")
        if best is not None:
            c1.metric("Mejor", f"${best:+,.2f}")
        if worst is not None:
            c2.metric("Peor", f"${worst:+,.2f}")


# ── Main render ───────────────────────────────────────────────────────────────


def render_trades(risk_out: dict, signal_out: dict, learning_mode: bool = False):
    precio_actual = _get_last_price()
    tamano_default = int(risk_out.get("tamano_posicion", 1))
    stop_default = float(risk_out.get("stop_loss", precio_actual - 200))
    take_default = float(risk_out.get("take_profit", precio_actual + 300))
    senal_default = signal_out.get("senal", "HOLD")

    _render_today_summary()
    st.divider()

    active = _get_active_trade()

    # ── Operación abierta ─────────────────────────────────────────────────
    if active:
        trade_id, fecha_ap, direccion, precio_entrada, tamano, stop, take = active
        st.subheader(f"🔴 Operación abierta — {direccion}")

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Abierta", (fecha_ap or "—")[:16])
        c2.metric("Dirección", direccion)
        c3.metric("Entrada", f"{precio_entrada:,.2f}")
        c4.metric("Contratos", tamano)
        c1.metric("Stop loss", f"{stop:,.2f}" if stop else "—")
        c2.metric("Take profit", f"{take:,.2f}" if take else "—")

        pnl_float = _calc_pnl(direccion, precio_entrada, precio_actual, tamano)
        if pnl_float >= 0:
            st.success(
                f"PnL flotante estimado: **${pnl_float:+,.2f}**  (precio actual {precio_actual:,.2f})"
            )
        else:
            st.error(
                f"PnL flotante estimado: **${pnl_float:+,.2f}**  (precio actual {precio_actual:,.2f})"
            )

        st.divider()
        st.subheader("Cerrar operación")
        with st.form("form_cierre"):
            col_a, col_b = st.columns(2)
            with col_a:
                precio_salida = st.number_input(
                    "Precio de salida",
                    min_value=1.0,
                    value=float(precio_actual),
                    step=0.25,
                )
            with col_b:
                motivo = st.selectbox("Motivo de cierre", ["Manual", "Stop", "Take"])
            cerrar = st.form_submit_button(
                "🔒 Cerrar Operación", type="primary", use_container_width=True
            )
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
        if learning_mode:
            st.subheader("🎓 Simular nueva operación (Modo Aprendizaje)")
            st.info("Esta operación se registrará como simulada. No afecta tus métricas reales.")
        else:
            st.subheader("📋 Registrar nueva operación")

        if senal_default == "BUY":
            st.success(f"SignalAgent sugiere: **{senal_default}**")
        elif senal_default == "SELL":
            st.error(f"SignalAgent sugiere: **{senal_default}**")
        else:
            st.info(f"SignalAgent sugiere: **{senal_default}**")

        # ── Mejora 6: Checklist (fuera del form para actualización reactiva) ──
        st.markdown("**Checklist antes de operar:**")
        check1 = st.checkbox("Revisé el semáforo (está verde o amarillo)", key="chk_semaforo")
        check2 = st.checkbox("El stop loss está puesto en Tradovate", key="chk_stop")
        check3 = st.checkbox("No he perdido 2 operaciones seguidas hoy", key="chk_racha")
        all_checked = check1 and check2 and check3

        if not all_checked:
            st.caption(":orange[Marca los 3 ítems para habilitar el botón de operación.]")

        with st.form("form_apertura"):
            col_a, col_b = st.columns(2)
            with col_a:
                dir_idx = 0 if senal_default in ("BUY", "HOLD") else 1
                direccion = st.selectbox("Dirección", ["BUY", "SELL"], index=dir_idx)
                precio_entrada = st.number_input(
                    "Precio de entrada",
                    min_value=1.0,
                    value=float(precio_actual),
                    step=0.25,
                )
                tamano = st.number_input(
                    "Contratos (MNQ)",
                    min_value=1,
                    max_value=50,
                    value=tamano_default,
                    step=1,
                )
            with col_b:
                stop = st.number_input(
                    "Stop loss",
                    min_value=1.0,
                    value=float(stop_default),
                    step=0.25,
                )
                take = st.number_input(
                    "Take profit",
                    min_value=1.0,
                    value=float(take_default),
                    step=0.25,
                )
                riesgo_usd = abs(precio_entrada - stop) / TICK_SIZE * TICK_VALUE * tamano
                st.metric("Riesgo en USD", f"${riesgo_usd:,.2f}")

            notas = st.text_area(
                "¿Por qué entras?",
                placeholder="Ej: ORB breakout confirmado, volumen alto, semáforo verde...",
                help="Documenta tu razonamiento para aprender de cada operación.",
            )

            btn_label = "🎓 Simular operación" if learning_mode else "🚀 Abrir Operación"
            abrir = st.form_submit_button(
                btn_label,
                type="primary",
                use_container_width=True,
                disabled=not all_checked,
            )
            if abrir:
                snapshot_data = json.dumps(
                    {
                        "risk": risk_out,
                        "signal": signal_out,
                        "timestamp": datetime.now().isoformat(),
                    }
                )
                with connect() as conn:
                    cur = conn.execute(
                        "INSERT INTO agent_snapshots (timestamp, outputs_json) VALUES (?, ?)",
                        (datetime.now().isoformat(), snapshot_data),
                    )
                    snap_id = cur.lastrowid
                    conn.execute(
                        "INSERT INTO trades (fecha_apertura, direccion, precio_entrada, "
                        "tamano, stop, take, snapshot_id, simulado, notas) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            datetime.now().isoformat(),
                            direccion,
                            precio_entrada,
                            tamano,
                            stop,
                            take,
                            snap_id,
                            1 if learning_mode else 0,
                            notas or None,
                        ),
                    )
                if learning_mode:
                    st.success(
                        f"🎓 Operación simulada {direccion} registrada a {precio_entrada:,.2f}"
                    )
                else:
                    st.success(f"✅ Operación {direccion} abierta a {precio_entrada:,.2f}")
                st.rerun()

    # ── Historial ─────────────────────────────────────────────────────────
    st.divider()
    st.subheader("📜 Últimas 10 operaciones cerradas")
    rows = _get_history(10)
    if not rows:
        st.info("No hay operaciones cerradas. Registra y cierra una para verla aquí.")
        return

    df_h = pd.DataFrame(
        rows,
        columns=[
            "Apertura",
            "Cierre",
            "Dir.",
            "Entrada",
            "Salida",
            "Contratos",
            "PnL ($)",
            "Motivo",
            "simulado",
            "Estrategia",
            "Contexto",
        ],
    )
    df_h["Tipo"] = df_h["simulado"].apply(lambda x: "🎓 SIM" if x else "💼 REAL")
    df_h["Apertura"] = df_h["Apertura"].apply(lambda x: (x or "")[:16])
    df_h["Cierre"] = df_h["Cierre"].apply(lambda x: (x or "")[:16])
    df_h["Entrada"] = df_h["Entrada"].apply(lambda x: f"{x:,.2f}" if x else "—")
    df_h["Salida"] = df_h["Salida"].apply(lambda x: f"{x:,.2f}" if x else "—")
    df_h["PnL ($)"] = df_h["PnL ($)"].apply(lambda x: f"${x:+,.2f}" if x is not None else "—")
    df_h["Contexto"] = df_h["Contexto"].apply(lambda x: (x or "")[:60])
    st.dataframe(
        df_h[
            [
                "Tipo",
                "Apertura",
                "Cierre",
                "Dir.",
                "Estrategia",
                "Entrada",
                "Salida",
                "Contratos",
                "PnL ($)",
                "Motivo",
                "Contexto",
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )
