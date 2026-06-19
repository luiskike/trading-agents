import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data.db import connect

TOURNAMENT_PATH = Path(__file__).parent.parent / "storage" / "strategy_tournament.json"


def _get_closed_trades():
    with connect() as conn:
        rows = conn.execute(
            "SELECT fecha_apertura, fecha_cierre, direccion, "
            "precio_entrada, precio_salida, tamano, pnl, motivo_cierre "
            "FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "AND (simulado IS NULL OR simulado = 0) "
            "ORDER BY fecha_cierre ASC"
        ).fetchall()
    return rows


def _get_atlas_trades():
    with connect() as conn:
        return conn.execute(
            "SELECT fecha_cierre, pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_cierre ASC"
        ).fetchall()


def _get_manual_trades():
    with connect() as conn:
        return conn.execute(
            "SELECT fecha_cierre, pnl FROM trades "
            "WHERE (autonoma IS NULL OR autonoma=0) "
            "AND (simulado IS NULL OR simulado=0) "
            "AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_cierre ASC"
        ).fetchall()


def _get_trades_por_estrategia():
    with connect() as conn:
        return conn.execute(
            "SELECT estrategia_principal, pnl, motivo_cierre, fecha_apertura "
            "FROM trades WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "AND estrategia_principal IS NOT NULL "
            "ORDER BY fecha_apertura ASC"
        ).fetchall()


def _get_motivos_cierre_autonomos():
    with connect() as conn:
        return conn.execute(
            "SELECT motivo_cierre, pnl FROM trades "
            "WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "AND motivo_cierre IS NOT NULL"
        ).fetchall()


def _win_rate_label(wr: float) -> str:
    if wr >= 55:
        return f":green[{wr:.1f}% — Excelente. Ganas más de la mitad de las veces.]"
    if wr >= 45:
        return f":blue[{wr:.1f}% — Bueno. Buen porcentaje de victorias.]"
    if wr >= 40:
        return f":orange[{wr:.1f}% — Aceptable si tu profit factor > 1.3]"
    return f":red[{wr:.1f}% — Preocupante. Revisa tus condiciones de entrada.]"


def _pf_label(pf: float) -> str:
    if pf == float("inf"):
        return ":green[∞ — Perfecto. Aún no has tenido pérdidas.]"
    if pf >= 2.0:
        return f":green[{pf:.2f} — Excelente. Por cada $1 perdido ganas ${pf:.1f}]"
    if pf >= 1.3:
        return f":blue[{pf:.2f} — Aceptable. El sistema tiene edge positivo.]"
    if pf >= 1.0:
        return f":orange[{pf:.2f} — Justo. Sin ventaja clara aún.]"
    return f":red[{pf:.2f} — Negativo. Estás perdiendo dinero en promedio.]"


def _dd_label(dd: float) -> str:
    if dd < 100:
        return f":green[${dd:,.2f} — Controlado. Dentro de los límites normales.]"
    if dd < 500:
        return f":orange[${dd:,.2f} — Moderado. Vigila el tamaño de posición.]"
    return f":red[${dd:,.2f} — Alto. Considera reducir el tamaño de posición.]"


def _get_model_info():
    with connect() as conn:
        row = conn.execute(
            "SELECT ruta_archivo, fecha_entrenamiento, metricas_json "
            "FROM model_versions WHERE agent_name='PredictionAgent' AND activo=1 "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return row


def _render_retrain_section():
    st.subheader("🔄 Reentrenamiento de modelos")

    model_row = _get_model_info()
    col_a, col_b = st.columns(2)

    with col_a:
        if model_row:
            ruta, fecha_ent, metricas_str = model_row
            metricas = json.loads(metricas_str) if metricas_str else {}
            acc = metricas.get("accuracy_test", None)
            st.info(
                f"**Modelo activo:** `{Path(ruta).name}`  \n**Accuracy:** {acc:.4f} ({acc:.1%})"
                if acc
                else "**Accuracy:** desconocido"
            )
            st.caption(f"Último entrenamiento: {(fecha_ent or '—')[:19]}")
        else:
            st.warning("No hay registro de versión activa del modelo en la DB.")

    with col_b:
        if st.button("🔄 Reentrenar modelos ahora", use_container_width=True, type="primary"):
            with st.spinner("Ejecutando reentrenamiento... (puede tardar varios minutos)"):
                try:
                    from training.retrain_scheduler import reentrenar_modelos

                    resultado = reentrenar_modelos()
                except Exception as exc:
                    st.error(f"Error durante el reentrenamiento: {exc}")
                    return

            status = resultado.get("status")
            if status == "skipped":
                st.warning(resultado.get("razon", "Sin trades suficientes."))
            elif status == "completado":
                res = resultado.get("resultado", "")
                acc_ant = resultado.get("acc_anterior", 0)
                acc_nva = resultado.get("acc_nueva", 0)
                diff = resultado.get("diferencia", 0)
                if res == "mejorado":
                    st.success(
                        f"✅ Modelo actualizado — Accuracy: {acc_ant:.4f} → {acc_nva:.4f} "
                        f"({diff:+.4f})"
                    )
                else:
                    st.warning(
                        f"⚠️ Modelo archivado (peor) — Accuracy: {acc_ant:.4f} → {acc_nva:.4f} "
                        f"({diff:+.4f}). Modelo anterior sigue activo."
                    )
                st.rerun()
            else:
                st.error(f"Estado desconocido: {resultado}")

    st.divider()


def render_metrics():
    _render_retrain_section()
    rows = _get_closed_trades()

    if not rows:
        st.info(
            "Aún no hay operaciones cerradas. "
            "Las métricas de rendimiento aparecerán aquí una vez que registres "
            "y cierres operaciones en la pestaña 📝 Operaciones."
        )
        return

    df = pd.DataFrame(
        rows,
        columns=[
            "fecha_apertura",
            "fecha_cierre",
            "direccion",
            "precio_entrada",
            "precio_salida",
            "tamano",
            "pnl",
            "motivo_cierre",
        ],
    )
    df["fecha_cierre"] = pd.to_datetime(df["fecha_cierre"])
    df["pnl"] = pd.to_numeric(df["pnl"], errors="coerce").fillna(0.0)

    # ── Métricas base ─────────────────────────────────────────────────────
    total_ops = len(df)
    wins = df[df["pnl"] > 0]
    losses = df[df["pnl"] < 0]
    win_rate = len(wins) / total_ops * 100

    sum_wins = wins["pnl"].sum()
    sum_losses = abs(losses["pnl"].sum())
    pf = (sum_wins / sum_losses) if sum_losses > 0 else float("inf")

    pnl_total = df["pnl"].sum()
    cum_pnl = df["pnl"].cumsum()
    running_max = cum_pnl.cummax()
    max_dd = float((running_max - cum_pnl).max())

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
    k1.metric("Total ops", total_ops)
    k2.metric("Win rate", f"{win_rate:.1f}%")
    k3.metric("Profit factor", f"{pf:.2f}" if pf != float("inf") else "∞")
    k4.metric("PnL acumulado", f"${pnl_total:+,.2f}")
    k5.metric("Drawdown máx.", f"${max_dd:,.2f}")
    k6.metric("Racha win/loss", f"{max_win_streak}W / {max_loss_streak}L")

    # ── Mejora 7: interpretaciones en lenguaje humano ─────────────────────
    with st.container(border=True):
        st.markdown("**¿Qué significan estos números?**")
        i1, i2, i3 = st.columns(3)
        with i1:
            st.markdown(f"Win rate: {_win_rate_label(win_rate)}")
        with i2:
            st.markdown(f"Profit factor: {_pf_label(pf)}")
        with i3:
            st.markdown(f"Drawdown: {_dd_label(max_dd)}")

    st.divider()

    # ── Equity curve manual ───────────────────────────────────────────────
    st.subheader("📈 Equity curve — operaciones manuales")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["fecha_cierre"],
            y=cum_pnl,
            mode="lines+markers",
            line=dict(color="limegreen", width=2),
            marker=dict(
                color=["limegreen" if p > 0 else "crimson" for p in df["pnl"]],
                size=9,
            ),
            name="Manual",
            fill="tozeroy",
            fillcolor="rgba(50,205,50,0.12)",
        )
    )
    fig.update_layout(
        height=300,
        template="plotly_dark",
        xaxis_title="Fecha cierre",
        yaxis_title="PnL acumulado ($)",
        margin=dict(l=10, r=10, t=20, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)

    # ── Equity curve ATLAS vs manual ──────────────────────────────────────
    st.subheader("📊 ATLAS vs tú — comparativa de equity")
    atlas_rows = _get_atlas_trades()
    manual_rows = _get_manual_trades()

    fig2 = go.Figure()
    if atlas_rows:
        df_a = pd.DataFrame(atlas_rows, columns=["fecha", "pnl"])
        df_a["fecha"] = pd.to_datetime(df_a["fecha"])
        df_a["pnl"] = pd.to_numeric(df_a["pnl"], errors="coerce").fillna(0.0)
        fig2.add_trace(
            go.Scatter(
                x=df_a["fecha"],
                y=df_a["pnl"].cumsum(),
                mode="lines+markers",
                name="ATLAS (autónomo)",
                line=dict(color="royalblue", width=2),
                fill="tozeroy",
                fillcolor="rgba(65,105,225,0.12)",
            )
        )
    if manual_rows:
        df_m = pd.DataFrame(manual_rows, columns=["fecha", "pnl"])
        df_m["fecha"] = pd.to_datetime(df_m["fecha"])
        df_m["pnl"] = pd.to_numeric(df_m["pnl"], errors="coerce").fillna(0.0)
        fig2.add_trace(
            go.Scatter(
                x=df_m["fecha"],
                y=df_m["pnl"].cumsum(),
                mode="lines+markers",
                name="Manual (tú)",
                line=dict(color="limegreen", width=2),
            )
        )

    if atlas_rows or manual_rows:
        fig2.update_layout(
            height=300,
            template="plotly_dark",
            xaxis_title="Fecha",
            yaxis_title="PnL acumulado ($)",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig2, use_container_width=True)
    else:
        st.info("Aún no hay operaciones autónomas de ATLAS para comparar.")

    st.divider()

    # ── Por qué cierra ATLAS sus operaciones (motivo_cierre) ──────────────
    st.subheader("🔍 Por qué cierra ATLAS sus operaciones")
    motivos_rows = _get_motivos_cierre_autonomos()
    if motivos_rows:
        df_mot = pd.DataFrame(motivos_rows, columns=["motivo", "pnl"])
        df_mot["pnl"] = pd.to_numeric(df_mot["pnl"], errors="coerce").fillna(0.0)

        resumen_mot = (
            df_mot.groupby("motivo")["pnl"]
            .agg(ops="count", pnl_total="sum", pnl_promedio="mean")
            .reset_index()
            .sort_values("ops", ascending=False)
        )

        fig3 = go.Figure(
            go.Bar(
                x=resumen_mot["motivo"],
                y=resumen_mot["ops"],
                marker_color=[
                    "limegreen" if v >= 0 else "crimson" for v in resumen_mot["pnl_total"]
                ],
                text=resumen_mot["pnl_total"].apply(lambda x: f"${x:+,.0f}"),
                textposition="outside",
            )
        )
        fig3.update_layout(
            height=300,
            template="plotly_dark",
            xaxis_title="Motivo de cierre",
            yaxis_title="Operaciones",
            margin=dict(l=10, r=10, t=20, b=10),
        )
        st.plotly_chart(fig3, use_container_width=True)

        st.caption(
            "El color indica si ese motivo, en conjunto, dejó ganancia (verde) "
            "o pérdida (rojo); la etiqueta muestra el PnL total acumulado por motivo. "
            "Útil para verificar el fix de salidas del 2026-06-08: si funciona, el peso "
            "de los cierres por 'LOSS' puro debería bajar frente a los cierres "
            "inteligentes (Auto-ObsidianContexto, Auto-CambioTendencia, etc.)."
        )

        display_mot = resumen_mot.copy()
        display_mot["PnL total"] = display_mot["pnl_total"].apply(lambda x: f"${x:+,.2f}")
        display_mot["PnL promedio"] = display_mot["pnl_promedio"].apply(lambda x: f"${x:+,.2f}")
        st.dataframe(
            display_mot[["motivo", "ops", "PnL total", "PnL promedio"]].rename(
                columns={
                    "motivo": "Motivo",
                    "ops": "Operaciones",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Aún no hay operaciones autónomas cerradas con motivo registrado.")

    st.divider()

    # ── Tabla completa ────────────────────────────────────────────────────
    st.subheader("📋 Historial completo de operaciones")
    display = df.copy()
    display["Resultado"] = display["pnl"].apply(lambda x: "✅ Win" if x > 0 else "❌ Loss")
    display["PnL ($)"] = display["pnl"].apply(lambda x: f"${x:+,.2f}")
    display["Entrada"] = display["precio_entrada"].apply(lambda x: f"{x:,.2f}" if x else "—")
    display["Salida"] = display["precio_salida"].apply(
        lambda x: f"{x:,.2f}" if x is not None else "—"
    )
    display["Apertura"] = display["fecha_apertura"].apply(lambda x: (x or "")[:16])
    display["Cierre"] = display["fecha_cierre"].dt.strftime("%Y-%m-%d %H:%M")

    st.dataframe(
        display[
            [
                "Apertura",
                "Cierre",
                "direccion",
                "Entrada",
                "Salida",
                "tamano",
                "PnL ($)",
                "Resultado",
                "motivo_cierre",
            ]
        ].rename(
            columns={
                "direccion": "Dir.",
                "tamano": "Contratos",
                "motivo_cierre": "Motivo",
            }
        ),
        use_container_width=True,
        hide_index=True,
    )

    # ── Rendimiento real por estrategia ──────────────────────────────────
    st.divider()
    st.subheader("🎯 Rendimiento real por estrategia (operaciones ATLAS)")
    est_rows = _get_trades_por_estrategia()
    if est_rows:
        from collections import defaultdict

        est_data: dict = defaultdict(lambda: {"ops": 0, "wins": 0, "pnl": 0.0, "horas": []})
        for estrategia, pnl_val, motivo, fecha_ap in est_rows:
            e = est_data[estrategia]
            e["ops"] += 1
            e["pnl"] += float(pnl_val or 0)
            if motivo == "WIN":
                e["wins"] += 1
            try:
                hora = int(fecha_ap[11:13])
                e["horas"].append(hora)
            except Exception:
                pass

        est_tabla = []
        for nombre, d in sorted(est_data.items()):
            wr = d["wins"] / d["ops"] * 100 if d["ops"] > 0 else 0
            mejor_hora = (
                f"{max(set(d['horas']), key=d['horas'].count):02d}:xx" if d["horas"] else "—"
            )
            est_tabla.append(
                {
                    "Estrategia": nombre,
                    "Ops": d["ops"],
                    "Win %": f"{wr:.0f}%",
                    "PnL ($)": f"${d['pnl']:+,.2f}",
                    "Mejor hora del día": mejor_hora,
                }
            )
        st.dataframe(est_tabla, use_container_width=True, hide_index=True)
    else:
        st.info("Sin operaciones con estrategia registrada aún.")

    # ── Mejora 7: tabla de estrategias por backtest ───────────────────────
    st.divider()
    st.subheader("🏆 Rendimiento histórico de estrategias (backtesting)")
    st.caption("Datos del torneo de backtesting sobre 2 años de velas horarias del NQ.")

    if not TOURNAMENT_PATH.exists():
        st.info("No hay datos del torneo. Corre: `python training/strategy_backtester.py`")
        return

    with open(TOURNAMENT_PATH) as f:
        tournament = json.load(f)

    strategies = tournament.get("strategies", [])
    ganadora = tournament.get("ganadora")

    rows = []
    for s in strategies:
        nombre = s.get("strategy", "?")
        n_ops = s.get("n_ops", 0)
        wr = s.get("win_rate", 0)
        pf_s = s.get("profit_factor", 0)
        pnl_s = s.get("pnl_total", 0)
        estado = "✅ Válida" if n_ops >= 20 else "⚠️ Pocas ops"
        rows.append(
            {
                "Estrategia": ("🏆 " if nombre == ganadora else "") + nombre,
                "Ops (backtest)": n_ops,
                "Win rate": f"{wr:.1f}%",
                "Profit Factor": f"{pf_s:.2f}",
                "PnL USD (backtest)": f"${pnl_s:+,.2f}",
                "Estado": estado,
            }
        )

    if rows:
        st.dataframe(rows, use_container_width=True, hide_index=True)
