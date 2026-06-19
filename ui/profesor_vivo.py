"""Panel Streamlit — Profesor en vivo (coaching en tiempo real + learning loop).

Vista interactiva del ProfesorTiempoReal: contexto vivo, evaluación de propuestas con
fricciones, y la revisión proceso-vs-resultado. Enseña razonamiento, NUNCA predice.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.profesor_tiempo_real import ProfesorTiempoReal  # noqa: E402
from data.db import connect  # noqa: E402


def _historial_revisadas(limite: int = 10):
    try:
        with connect() as conn:
            return conn.execute(
                "SELECT id, direccion, tesis, precio_entrada, resultado, mfe_pts, mae_pts, "
                "veredicto_proceso FROM decisiones_profesor WHERE estado='revisada' "
                "ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
    except Exception:
        return []


def _abiertas(limite: int = 10):
    try:
        with connect() as conn:
            return conn.execute(
                "SELECT id, direccion, tesis, precio_entrada, invalidacion, regimen "
                "FROM decisiones_profesor WHERE estado='abierta' ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
    except Exception:
        return []


def render_profesor_vivo():
    prof = ProfesorTiempoReal()
    e = prof.estado()
    ag = e["agentes"]
    reg = ag.get("RegimeAgent", {}).get("data", {}).get("regimen", "?")

    st.subheader("🎓 Profesor en vivo")
    st.caption(
        "Enseña contexto y razonamiento para que desarrolles tu criterio. "
        "**Nunca predice** — el proyecto demostró que las señales OHLCV no tienen edge."
    )

    c = st.columns(4)
    c[0].metric("NQ", f"{e['precio']:,.2f}")
    lo, hi = e["rango"]
    c[1].metric("Rango día", f"{lo:,.0f}–{hi:,.0f}" if lo and hi else "—")
    c[2].metric("Régimen", reg)
    c[3].metric("Ops hoy", e["ops_hoy"])
    if e["stale_min"] > 5:
        st.warning(
            f"⏸ Datos con {e['stale_min']:.0f} min de antigüedad "
            "(¿mercado cerrado/pausa?). Se muestra el último estado conocido."
        )

    # ── coaching narrativo ──
    st.markdown("#### 📊 Coaching del momento")
    st.markdown(prof.coaching_actual(html=False).replace("\n", "  \n"))

    st.divider()

    # ── evaluar propuesta ──
    st.markdown("#### 🧪 Evalúa tu propuesta")
    st.caption(
        "Registra tu tesis y stop. El profesor señala fricciones (no aprueba) y lo "
        "guarda para revisarlo luego contra el mercado real."
    )
    with st.form("eval_propuesta", clear_on_submit=False):
        cc = st.columns([1, 1, 1])
        direccion = cc[0].selectbox("Dirección", ["BUY", "SELL"])
        stop = cc[1].number_input("Stop / invalidación", value=0.0, step=1.0, format="%.2f")
        target = cc[2].number_input("Objetivo (opcional)", value=0.0, step=1.0, format="%.2f")
        tesis = st.text_input(
            "Tu tesis en UNA frase", placeholder="ej: rechazo en resistencia con volumen"
        )
        enviar = st.form_submit_button("Evaluar y registrar")
    if enviar:
        if not tesis.strip():
            st.error("Escribe tu tesis primero — si no la puedes articular, no operes.")
        else:
            txt = prof.evaluar_propuesta(
                direccion, tesis, invalidacion=stop or None, objetivo=target or None
            )
            st.info(txt)

    st.divider()

    # ── learning loop ──
    st.markdown("#### 🔁 Learning loop — revisión proceso vs resultado")
    col_a, col_b = st.columns([1, 3])
    if col_a.button("Revisar decisiones maduras"):
        revs = prof.revisar_decisiones()
        if not revs:
            st.write("Nada listo para revisar todavía (necesitan ~mercado posterior suficiente).")
        for r in revs:
            st.success(r)

    abiertas = _abiertas()
    if abiertas:
        st.markdown("**Decisiones abiertas (esperando resultado):**")
        st.dataframe(
            [
                {
                    "#": r[0],
                    "Dir": r[1],
                    "Entrada": f"{r[3]:,.2f}",
                    "Stop": f"{r[4]:,.2f}" if r[4] else "—",
                    "Régimen": r[5],
                    "Tesis": r[2],
                }
                for r in abiertas
            ],
            use_container_width=True,
            hide_index=True,
        )

    revisadas = _historial_revisadas()
    if revisadas:
        st.markdown("**Historial revisado (tu aprendizaje):**")
        st.dataframe(
            [
                {
                    "#": r[0],
                    "Dir": r[1],
                    "Resultado": r[4],
                    "MFE": f"+{r[5]:.0f}" if r[5] is not None else "—",
                    "MAE": f"-{r[6]:.0f}" if r[6] is not None else "—",
                    "Lección": (r[7] or "")[:90] + "…" if r[7] and len(r[7]) > 90 else (r[7] or ""),
                    "Tesis": r[2],
                }
                for r in revisadas
            ],
            use_container_width=True,
            hide_index=True,
        )
    elif not abiertas:
        st.caption(
            "Aún no hay decisiones registradas. Usa el formulario de arriba antes de operar."
        )
