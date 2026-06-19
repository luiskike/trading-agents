"""Pestaña Configuración — panel centralizado que guarda en config.yaml."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import streamlit as st
import yaml

CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"

DEFAULTS = {
    "atlas": {
        "capital_autonomo": 10000,
        "max_ops_dia": 3,
        "drawdown_limite_pct": 3,
        "confianza_minima": 60,
        "hora_inicio": "08:30",
        "hora_fin": "15:00",
    },
    "modelos": {
        "frecuencia_reentrenamiento": "semanal",
        "min_ops_reentrenar": 20,
    },
    "notificaciones": {
        "senales": True,
        "ops_cerradas": True,
        "modelo_update": True,
        "mercado_open": True,
    },
    "sistema": {
        "intervalo_actualizacion": 60,
    },
}


def _cargar_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f) or {}


def _guardar_config(cfg: dict):
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(cfg, f, allow_unicode=True, default_flow_style=False)


def _get(cfg: dict, section: str, key: str):
    return cfg.get(section, {}).get(key, DEFAULTS.get(section, {}).get(key))


def render_config_panel():
    st.header("⚙️ Configuración del sistema")

    cfg = _cargar_config()
    cambios: dict = {}

    # ── Sección ATLAS ─────────────────────────────────────────────────────────
    st.subheader("🤖 ATLAS — Motor autónomo")
    with st.container(border=True):
        col1, col2 = st.columns(2)
        with col1:
            capital = st.number_input(
                "Capital para paper trading ($)",
                min_value=1_000,
                max_value=1_000_000,
                value=int(_get(cfg, "atlas", "capital_autonomo")),
                step=1_000,
            )
            max_ops = st.slider(
                "Máximo de operaciones diarias",
                min_value=1,
                max_value=5,
                value=int(_get(cfg, "atlas", "max_ops_dia")),
            )
            drawdown_pct = st.slider(
                "Límite de drawdown diario (%)",
                min_value=1,
                max_value=5,
                value=int(_get(cfg, "atlas", "drawdown_limite_pct")),
            )
        with col2:
            confianza = st.slider(
                "Confianza mínima para entrar (%)",
                min_value=50,
                max_value=80,
                value=int(_get(cfg, "atlas", "confianza_minima")),
            )
            hora_inicio = st.text_input(
                "Horario activo — desde (hora Colombia, HH:MM)",
                value=str(_get(cfg, "atlas", "hora_inicio")),
            )
            hora_fin = st.text_input(
                "Horario activo — hasta (hora Colombia, HH:MM)",
                value=str(_get(cfg, "atlas", "hora_fin")),
            )
        cambios["atlas"] = {
            "capital_autonomo": capital,
            "max_ops_dia": max_ops,
            "drawdown_limite_pct": drawdown_pct,
            "confianza_minima": confianza,
            "hora_inicio": hora_inicio,
            "hora_fin": hora_fin,
        }

    # ── Sección Modelos ───────────────────────────────────────────────────────
    st.subheader("🧠 Modelos de predicción")
    with st.container(border=True):
        col3, col4 = st.columns(2)
        with col3:
            frecuencia = st.selectbox(
                "Frecuencia de reentrenamiento",
                options=["diario", "semanal"],
                index=0 if _get(cfg, "modelos", "frecuencia_reentrenamiento") == "diario" else 1,
            )
            min_ops = st.number_input(
                "Mínimo de operaciones para reentrenar",
                min_value=10,
                max_value=50,
                value=int(_get(cfg, "modelos", "min_ops_reentrenar")),
                step=5,
            )
        with col4:
            # Info del modelo activo
            from data.db import connect

            with connect() as conn:
                row = conn.execute(
                    "SELECT ruta_archivo, fecha_entrenamiento FROM model_versions "
                    "WHERE activo=1 ORDER BY id DESC LIMIT 1"
                ).fetchone()
            if row:
                st.info(
                    f"**Modelo activo:** `{Path(row[0]).name}`  \nEntrenado: {(row[1] or '—')[:19]}"
                )
                if st.button("🔄 Revertir modelo anterior"):
                    with connect() as conn:
                        rows_v = conn.execute(
                            "SELECT id FROM model_versions ORDER BY id DESC LIMIT 2"
                        ).fetchall()
                    if len(rows_v) >= 2:
                        prev_id = rows_v[1][0]
                        with connect() as conn:
                            conn.execute("UPDATE model_versions SET activo=0")
                            conn.execute(
                                "UPDATE model_versions SET activo=1 WHERE id=?", (prev_id,)
                            )
                        st.success("Modelo anterior restaurado.")
                    else:
                        st.warning("No hay modelo anterior disponible.")
            else:
                st.warning("Sin modelo activo registrado en la base de datos.")
        cambios["modelos"] = {
            "frecuencia_reentrenamiento": frecuencia,
            "min_ops_reentrenar": int(min_ops),
        }

    # ── Sección Notificaciones ────────────────────────────────────────────────
    st.subheader("🔔 Notificaciones de escritorio")
    with st.container(border=True):
        col5, col6 = st.columns(2)
        with col5:
            n_senales = st.toggle(
                "Notificar señales nuevas",
                value=bool(_get(cfg, "notificaciones", "senales")),
            )
            n_ops = st.toggle(
                "Notificar operaciones cerradas",
                value=bool(_get(cfg, "notificaciones", "ops_cerradas")),
            )
        with col6:
            n_modelo = st.toggle(
                "Notificar actualización de modelo",
                value=bool(_get(cfg, "notificaciones", "modelo_update")),
            )
            n_mercado = st.toggle(
                "Notificar apertura de mercado",
                value=bool(_get(cfg, "notificaciones", "mercado_open")),
            )
        cambios["notificaciones"] = {
            "senales": n_senales,
            "ops_cerradas": n_ops,
            "modelo_update": n_modelo,
            "mercado_open": n_mercado,
        }

    # ── Sección Sistema ───────────────────────────────────────────────────────
    st.subheader("🖥️ Sistema")
    with st.container(border=True):
        intervalo = st.selectbox(
            "Frecuencia de actualización del dashboard",
            options=[30, 60, 120, 300],
            index=[30, 60, 120, 300].index(int(_get(cfg, "sistema", "intervalo_actualizacion")))
            if int(_get(cfg, "sistema", "intervalo_actualizacion")) in [30, 60, 120, 300]
            else 1,
            format_func=lambda x: f"Cada {x} segundos",
        )
        cambios["sistema"] = {"intervalo_actualizacion": intervalo}

    st.divider()

    # ── Guardar ───────────────────────────────────────────────────────────────
    col_save, col_reset = st.columns([3, 1])
    with col_save:
        if st.button("💾 Guardar configuración", type="primary", use_container_width=True):
            cfg_actual = _cargar_config()
            for seccion, valores in cambios.items():
                if seccion not in cfg_actual:
                    cfg_actual[seccion] = {}
                cfg_actual[seccion].update(valores)
            # Mantener secciones existentes (trading, datos, etc.)
            _guardar_config(cfg_actual)
            st.success(
                "Configuración guardada en `config.yaml`. Reinicia el motor para aplicar cambios."
            )

    with col_reset:
        if st.button("↩ Restaurar defaults", use_container_width=True):
            cfg_actual = _cargar_config()
            for seccion, valores in DEFAULTS.items():
                cfg_actual[seccion] = valores.copy()
            _guardar_config(cfg_actual)
            st.success("Configuración restablecida.")
            st.rerun()
