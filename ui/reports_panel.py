"""Panel de Reportes ATLAS — pestaña Reports del dashboard."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import streamlit as st

from core.report_generator import REPORTS_DIR, ReportGenerator, _semana_desde_inicio
from data.db import connect


def _metricas_rapidas() -> dict:
    """Calcula métricas clave en tiempo real sin generar archivo."""
    from datetime import timedelta

    now = datetime.now(UTC)
    since_7d = (now - timedelta(days=7)).isoformat()
    since_30d = (now - timedelta(days=30)).isoformat()

    with connect() as conn:
        # Totales generales
        total = conn.execute(
            "SELECT COUNT(*) FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchone()[0]

        # Última semana
        rows_7d = conn.execute(
            "SELECT pnl FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "AND pnl IS NOT NULL AND fecha_apertura >= ?",
            (since_7d,),
        ).fetchall()
        pnls_7d = [r[0] for r in rows_7d]

        # Último mes
        rows_30d = conn.execute(
            "SELECT pnl FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "AND pnl IS NOT NULL AND fecha_apertura >= ?",
            (since_30d,),
        ).fetchall()
        pnls_30d = [r[0] for r in rows_30d]

        # Semanas sin datos negativos
        ok_weeks = 0
        for w in range(8):
            s = (now - timedelta(days=7 * (w + 1))).isoformat()
            e = (now - timedelta(days=7 * w)).isoformat()
            row = conn.execute(
                "SELECT COALESCE(SUM(pnl), 0) FROM trades WHERE autonoma=1 "
                "AND fecha_cierre IS NOT NULL AND fecha_apertura >= ? AND fecha_apertura < ?",
                (s, e),
            ).fetchone()
            if row[0] is not None and float(row[0]) >= 0:
                ok_weeks += 1
            else:
                break

        # Mejor estrategia (últimas 4 semanas)
        since_4w = (now - timedelta(days=28)).isoformat()
        strat_rows = conn.execute(
            "SELECT estrategia_principal, COUNT(*) as ops, "
            "SUM(CASE WHEN pnl>0 THEN 1 ELSE 0 END) as wins, SUM(pnl) as total "
            "FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL "
            "AND fecha_apertura >= ? GROUP BY estrategia_principal",
            (since_4w,),
        ).fetchall()

    def _stats(pnls):
        if not pnls:
            return 0, 0.0, 0.0
        wins = sum(1 for p in pnls if p > 0)
        wr = wins / len(pnls) * 100 if pnls else 0
        pnl_sum = sum(pnls)
        return len(pnls), wr, pnl_sum

    ops7, wr7, pnl7 = _stats(pnls_7d)
    ops30, wr30, pnl30 = _stats(pnls_30d)

    mejor_strat = None
    if strat_rows:
        mejor_strat = max(strat_rows, key=lambda r: (r[2] / r[1]) if r[1] > 0 else 0)

    return {
        "total_ops": total,
        "semana_proyecto": _semana_desde_inicio(),
        "ops_7d": ops7,
        "wr_7d": wr7,
        "pnl_7d": pnl7,
        "ops_30d": ops30,
        "wr_30d": wr30,
        "pnl_30d": pnl30,
        "semanas_positivas": ok_weeks,
        "mejor_strat": mejor_strat[0] if mejor_strat else "—",
    }


def _listar_reportes_info() -> list[dict]:
    """Lista reportes con metadatos básicos del nombre de archivo."""
    if not REPORTS_DIR.exists():
        return []
    archivos = sorted(REPORTS_DIR.glob("*.txt"), reverse=True)
    infos = []
    for f in archivos:
        mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=UTC)
        infos.append(
            {
                "nombre": f.name,
                "ruta": str(f),
                "fecha": mtime.strftime("%Y-%m-%d %H:%M"),
                "tamanio": f"{f.stat().st_size / 1024:.1f} KB",
            }
        )
    return infos


def render_reports_panel():
    st.header("📋 Reportes ATLAS")

    gen = ReportGenerator()

    # ── Vista previa en tiempo real ───────────────────────────────────────────
    with st.expander("📊 Vista previa en tiempo real", expanded=True):
        try:
            m = _metricas_rapidas()
        except Exception as exc:
            st.error(f"Error cargando métricas: {exc}")
            m = {}

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Semana de proyecto", m.get("semana_proyecto", "—"))
        col2.metric("Ops totales (ATLAS)", m.get("total_ops", 0))
        col3.metric("WR últimos 7 días", f"{m.get('wr_7d', 0):.1f}%")
        col4.metric("PnL últimos 7 días", f"${m.get('pnl_7d', 0):.2f}")

        col5, col6, col7, col8 = st.columns(4)
        col5.metric("Ops último mes", m.get("ops_30d", 0))
        col6.metric("WR último mes", f"{m.get('wr_30d', 0):.1f}%")
        col7.metric("PnL último mes", f"${m.get('pnl_30d', 0):.2f}")
        col8.metric("Semanas positivas", m.get("semanas_positivas", 0))

        if m.get("mejor_strat") and m["mejor_strat"] != "—":
            st.info(f"🏆 Mejor estrategia (4 semanas): **{m['mejor_strat']}**")

    st.divider()

    # ── Generar reportes ──────────────────────────────────────────────────────
    col_a, col_b = st.columns(2)

    with col_a:
        st.subheader("📋 Reporte Semanal")
        if st.button("📋 Generar Reporte Semanal", use_container_width=True, type="primary"):
            with st.spinner("Generando reporte…"):
                try:
                    ruta = gen.generate_weekly_report()
                    st.success(f"✅ Reporte guardado en:\n`{ruta}`")
                    st.session_state["reporte_generado"] = True
                except Exception as exc:
                    st.error(f"Error al generar reporte: {exc}")

    with col_b:
        st.subheader("📅 Reporte Mensual")
        if st.button("📅 Generar Reporte Mensual", use_container_width=True):
            with st.spinner("Generando reporte mensual…"):
                try:
                    ruta = gen.generate_monthly_report()
                    st.success(f"✅ Reporte mensual guardado en:\n`{ruta}`")
                    st.session_state["reporte_generado"] = True
                except Exception as exc:
                    st.error(f"Error al generar reporte mensual: {exc}")

    st.divider()

    # ── Ver último reporte ────────────────────────────────────────────────────
    st.subheader("📄 Último reporte generado")

    if st.button("📄 Ver Reporte Anterior", use_container_width=False):
        st.session_state["mostrar_ultimo"] = True

    if st.session_state.get("mostrar_ultimo") or st.session_state.get("reporte_generado"):
        try:
            texto = gen.leer_ultimo_reporte()
            if texto:
                st.text_area("Contenido del reporte", texto, height=500, disabled=True)
            else:
                st.info("No hay reportes generados todavía. Haz clic en 'Generar Reporte Semanal'.")
        except Exception as exc:
            st.error(f"Error leyendo reporte: {exc}")

    st.divider()

    # ── Historial de reportes ─────────────────────────────────────────────────
    st.subheader("🗂️ Historial de reportes")

    reportes = _listar_reportes_info()

    if not reportes:
        st.info("Sin reportes generados aún.")
    else:
        # Tabla
        cols_head = st.columns([3, 2, 1, 1])
        cols_head[0].markdown("**Archivo**")
        cols_head[1].markdown("**Fecha generación**")
        cols_head[2].markdown("**Tamaño**")
        cols_head[3].markdown("**Ver**")

        for rep in reportes:
            c1, c2, c3, c4 = st.columns([3, 2, 1, 1])
            c1.code(rep["nombre"], language=None)
            c2.write(rep["fecha"])
            c3.write(rep["tamanio"])
            if c4.button("👁", key=f"ver_{rep['nombre']}"):
                try:
                    contenido = Path(rep["ruta"]).read_text(encoding="utf-8")
                    st.session_state["reporte_seleccionado"] = contenido
                    st.session_state["reporte_sel_nombre"] = rep["nombre"]
                except Exception as exc:
                    st.error(f"Error: {exc}")

        if st.session_state.get("reporte_seleccionado"):
            st.markdown(f"**{st.session_state.get('reporte_sel_nombre', '')}**")
            st.text_area(
                "Contenido",
                st.session_state["reporte_seleccionado"],
                height=500,
                disabled=True,
                key="ta_historico",
            )

    st.divider()

    # ── Configuración de generación automática ────────────────────────────────
    st.subheader("⚙️ Generación automática")
    st.info(
        "El motor ATLAS genera automáticamente el reporte semanal cada **domingo a las 8:00 AM Colombia** "
        "(13:00 UTC) cuando `atlas_runner.py` está activo."
    )

    with st.expander("📌 Criterios de graduación actuales"):
        try:
            texto = gen.leer_ultimo_reporte()
            if texto and "CRITERIOS DE GRADUACIÓN" in texto:
                inicio = texto.index("CRITERIOS DE GRADUACIÓN")
                bloque = texto[inicio : inicio + 2000]
                st.text(bloque)
            else:
                st.markdown("""
**Nivel 1 – Demo real (cuenta Apex/TopStep evaluación)**
- 200+ operaciones simuladas con WR > 52%
- Profit Factor > 1.3
- Drawdown máximo diario < 5%
- 4+ semanas consecutivas positivas
- Menos de 5 errores críticos del sistema

**Nivel 2 – Cuenta fondeada Apex ($50K)**
- 500+ operaciones con WR > 55%
- Profit Factor > 1.5
- Drawdown máximo < 3%
- 8+ semanas consecutivas positivas
- Win rate personal > 50%
- Sin semanas negativas en el último mes
                """)
        except Exception:
            pass
