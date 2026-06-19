"""Pestaña ATLAS Profesor — sistema de aprendizaje personalizado."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import plotly.graph_objects as go
import streamlit as st

from data.db import (
    connect,
    obtener_lesson_reciente,
    obtener_trader_profile,
)

TOURNAMENT_PATH = Path(__file__).parent.parent / "storage" / "strategy_tournament.json"

# ── Datos de estrategias ──────────────────────────────────────────────────────

ESTRATEGIAS_INFO = {
    "ORB": {
        "emoji": "🚀",
        "titulo": "Opening Range Breakout (ORB)",
        "que_es": (
            "La estrategia ORB captura el movimiento explosivo que ocurre cuando el "
            "precio rompe el rango formado en las primeras horas de la sesión. "
            "El NQ establece un máximo y un mínimo entre las 9am y 11am (hora NY), "
            "y cuando el precio supera ese rango con fuerza, sigue la dirección del breakout."
        ),
        "cuando_funciona": (
            "Funciona mejor en días con catalizadores claros: reportes de empleo, decisiones de la Fed, "
            "datos de inflación. Si el mercado abre con gap y volumen alto, el ORB suele tener seguimiento. "
            "Los martes y miércoles históricamente tienen mejores breakouts en el NQ."
        ),
        "cuando_no": (
            "Falla en días de rango estrecho sin noticias. Si el NQ abre plano y el volumen "
            "es bajo, el breakout es falso y el precio regresa al rango. "
            "Evitar en viernes por la tarde y días previos a festivos."
        ),
        "por_que_nq": (
            "El NQ (Nasdaq 100) es muy sensible a noticias tecnológicas y datos macro. "
            "Los grandes fondos colocan órdenes masivas en la apertura, creando el rango "
            "inicial. Cuando esas órdenes se agotan y entran nuevos compradores/vendedores, "
            "el precio 'explota' fuera del rango."
        ),
    },
    "VWAP": {
        "emoji": "🎯",
        "titulo": "VWAP Reversion",
        "que_es": (
            "VWAP (Volume Weighted Average Price) es el precio promedio ponderado por volumen "
            "del día. Los grandes institucionales usan el VWAP como referencia de 'precio justo'. "
            "Cuando el precio se aleja demasiado del VWAP, tiende a regresar — esa es la señal."
        ),
        "cuando_funciona": (
            "Funciona excelente en días de rango o mercados laterales. "
            "Cuando el precio se desvía más de 1.5 desviaciones estándar del VWAP, "
            "hay una alta probabilidad de reversión hacia él. "
            "Es la estrategia más consistente del NQ — el backtesting muestra 62% win rate."
        ),
        "cuando_no": (
            "Falla en tendencias fuertes. Si el NQ está en modo 'rally' o 'crash', "
            "el precio puede alejarse del VWAP todo el día sin regresar. "
            "En días con noticias muy alcistas o bajistas, evitar contra-tendencia."
        ),
        "por_que_nq": (
            "Los market makers del NQ usan algoritmos que ejecutan grandes órdenes "
            "cerca del VWAP para minimizar impacto de mercado. Esto crea una 'gravedad' "
            "natural hacia el VWAP durante el día, especialmente en la sesión RTH (9:30-16:00 ET)."
        ),
    },
    "EMA": {
        "emoji": "📈",
        "titulo": "EMA Trend Following",
        "que_es": (
            "Sigue la tendencia usando el cruce de medias exponenciales (EMA). "
            "Cuando la EMA rápida cruza por encima de la EMA lenta, es señal de compra; "
            "cuando cruza por debajo, venta. Simple pero efectivo en mercados con dirección."
        ),
        "cuando_funciona": (
            "En mercados con tendencia clara y sostenida. Si el NQ lleva varios días "
            "subiendo o bajando con momentum, los cruces de EMA dan entradas de continuación. "
            "Funciona bien en marcos de tiempo de 1 hora con tendencias que duran días."
        ),
        "cuando_no": (
            "Es la estrategia más débil del portafolio (31% win rate en backtesting). "
            "En mercados de rango genera muchas señales falsas — el precio cruza las EMAs "
            "constantemente sin dirección. Requiere filtros adicionales de tendencia."
        ),
        "por_que_nq": (
            "El NQ tiende a hacer movimientos de tendencia cuando hay narrativas macro claras "
            "(IA, tasas de interés). Pero también tiene mucho ruido intradiario que confunde "
            "las EMAs. Por eso su win rate en backtesting es el más bajo de las 5 estrategias."
        ),
    },
    "SupplyDemand": {
        "emoji": "🏗️",
        "titulo": "Supply & Demand Zones",
        "que_es": (
            "Identifica zonas donde hubo desequilibrio entre oferta y demanda en el pasado. "
            "Una 'zona de demanda' es un precio donde compradores institucionales entraron "
            "masivamente; una 'zona de oferta' es donde vendedores grandes tomaron posición. "
            "El precio tiende a reaccionar cuando regresa a estas zonas."
        ),
        "cuando_funciona": (
            "En días donde el precio regresa a testear niveles previos de alta actividad. "
            "Si el NQ cae hasta una zona de demanda identificada y muestra rechazo "
            "(velas con sombra larga), es una buena entrada de compra."
        ),
        "cuando_no": (
            "Si el precio perfora la zona con alto volumen, la zona quedó invalidada. "
            "No operar zonas muy antiguas (más de 30 días) porque el contexto cambió. "
            "En noticias inesperadas, las zonas pueden ser perforadas sin piedad."
        ),
        "por_que_nq": (
            "El NQ respeta zonas de oferta/demanda porque los fondos institucionales "
            "tienen órdenes pendientes en esos niveles. Cuando el precio regresa, "
            "esas órdenes se activan y crean el movimiento. "
            "El 40% win rate con PF 1.36 indica que cuando funciona, las ganancias son mayores que las pérdidas."
        ),
    },
    "FirstPullback": {
        "emoji": "🔄",
        "titulo": "First Pullback",
        "que_es": (
            "Captura el primer retroceso después de un breakout. Cuando el precio rompe "
            "un nivel importante y luego 'pullback' (retrocede levemente), entra en la "
            "dirección del breakout. Es una entrada de continuación con mejor precio que el breakout original."
        ),
        "cuando_funciona": (
            "Después de breakouts limpios de niveles clave (máximos del día anterior, "
            "niveles redondos como 19,000 o 20,000). El primer pullback es la mejor "
            "oportunidad de entrada porque el riesgo es menor y el stop claro."
        ),
        "cuando_no": (
            "Si el 'pullback' se convierte en reversión completa, la señal falla. "
            "Con solo 37% win rate en backtesting es la estrategia más conservadora. "
            "Requiere confirmación adicional de volumen para filtrar falsas señales."
        ),
        "por_que_nq": (
            "El NQ es conocido por sus movimientos de 'compra el dip'. Grandes fondos "
            "que no pudieron entrar en el breakout esperan el pullback. Ese flujo institucional "
            "es el que crea el movimiento de continuación que captura esta estrategia."
        ),
    },
}

GLOSARIO = [
    (
        "ATR",
        "Average True Range",
        "Mide la volatilidad promedio del mercado en N velas. Si el ATR del NQ es 25 puntos, "
        "el mercado se mueve en promedio 25 puntos por vela.",
        "RiskAgent",
        "Stop loss y take profit",
    ),
    (
        "Backtesting",
        "Backtesting",
        "Probar una estrategia con datos históricos para ver cómo hubiera funcionado en el pasado. "
        "ATLAS probó sus 5 estrategias en 2 años de velas horarias del NQ.",
        "Todas",
        "Validación de estrategias",
    ),
    (
        "Bollinger Bands",
        "Bandas de Bollinger",
        "Envuelven el precio a ±2 desviaciones estándar de la media. "
        "Cuando el precio toca la banda superior, puede estar sobrecomprado. "
        "En el NQ: si el precio supera la banda superior en 20,000, señal de sobrecompra.",
        "TechnicalAgent",
        "Filtro de extremos",
    ),
    (
        "Breakout",
        "Breakout / Ruptura",
        "El precio rompe un nivel clave (resistencia o soporte) con fuerza y volumen. "
        "Ejemplo: NQ rompió 20,000 al alza después de 3 días rondando ese nivel.",
        "ORB, FirstPullback",
        "Entrada de tendencia",
    ),
    (
        "BUY",
        "Señal de Compra",
        "El sistema detecta condiciones para comprar (ir largo). "
        "Ganas si el precio sube. En MNQ: cada punto vale $2.",
        "SignalAgent",
        "Dirección de operación",
    ),
    (
        "Demand Zone",
        "Zona de Demanda",
        "Nivel de precio donde compradores institucionales entraron masivamente en el pasado. "
        "Cuando el NQ regresa a 19,200 (zona de demanda), suele rebotar al alza.",
        "SupplyDemand",
        "Entrada de compra",
    ),
    (
        "Divergencia",
        "Divergencia",
        "El precio hace un nuevo máximo pero el indicador (RSI, MACD) no lo acompaña. "
        "Señal de que el movimiento puede agotarse. Ejemplo: NQ en 20,500 máximo pero RSI en 65 (no 75).",
        "TechnicalAgent",
        "Señal de debilidad",
    ),
    (
        "Drawdown",
        "Drawdown / Pérdida máxima",
        "La caída máxima desde un pico hasta un valle en la curva de capital. "
        "Si tenías $10,000 y caíste a $9,200, tu drawdown fue $800 (8%).",
        "RiskAgent",
        "Control de riesgo",
    ),
    (
        "EMA",
        "Media Móvil Exponencial",
        "Promedio del precio que da más peso a las velas recientes. "
        "EMA 20 en NQ: promedio de los últimos 20 períodos ponderando los más recientes.",
        "EMA Strategy",
        "Seguimiento de tendencia",
    ),
    (
        "Futuros",
        "Contratos de Futuros",
        "Acuerdos para comprar/vender un activo en una fecha futura a un precio acordado hoy. "
        "NQ y MNQ son futuros del Nasdaq 100.",
        "Todas",
        "Instrumento de trading",
    ),
    (
        "HOLD",
        "Señal de Espera",
        "El sistema no detecta condiciones claras para operar. "
        "Es la señal más frecuente — no operar es una decisión válida.",
        "SignalAgent",
        "Estado neutral",
    ),
    (
        "Liquidez",
        "Liquidez",
        "Qué tan fácil es entrar y salir de una posición sin mover el precio. "
        "El NQ es muy líquido durante RTH (9:30-16:00 ET). A las 2am, la liquidez es baja.",
        "Todas",
        "Calidad de ejecución",
    ),
    (
        "LSTM",
        "Long Short-Term Memory",
        "Red neuronal especializada en encontrar patrones en secuencias de tiempo. "
        "ATLAS usa LSTM para predecir si el NQ subirá o bajará en la próxima vela.",
        "PredictionAgent",
        "Predicción",
    ),
    (
        "MACD",
        "MACD",
        "Indicador de momentum basado en diferencia de dos EMAs. "
        "Cuando la línea MACD cruza la señal al alza, es señal de compra. "
        "En NQ: MACD cruzando en 19,500 dio señal que resultó en +80 puntos.",
        "TechnicalAgent",
        "Momentum",
    ),
    (
        "MNQ",
        "Micro Nasdaq",
        "Contrato de futuros = 1/10 del NQ. Cada punto vale $2 (vs $20 del NQ). "
        "Ideal para traders con capital menor a $50,000. ATLAS opera MNQ.",
        "Todas",
        "Instrumento",
    ),
    (
        "Modo Paper Trading",
        "Paper Trading",
        "Operar con dinero ficticio para practicar sin riesgo real. "
        "ATLAS opera en paper trading: genera señales reales pero no ejecuta en mercado.",
        "BackgroundEngine",
        "Simulación",
    ),
    (
        "NQ",
        "Nasdaq 100 Futures (E-mini)",
        "Contrato de futuros sobre el índice Nasdaq 100. Incluye Apple, Microsoft, Nvidia, etc. "
        "Cada punto vale $20. El NQ cotiza 23 horas al día en CME.",
        "Todas",
        "Activo principal",
    ),
    (
        "PnL",
        "Profit and Loss",
        "Ganancia o pérdida de una operación o período. "
        "PnL = (precio salida - precio entrada) × tamaño × valor por punto. "
        "En MNQ: si entras en 19,000 y sales en 19,050, PnL = 50 × 1 × $2 = $100.",
        "Todas",
        "Resultado",
    ),
    (
        "Profit Factor",
        "Factor de Ganancia",
        "Total ganancias / Total pérdidas. PF > 1 = sistema rentable. "
        "VWAP tiene PF 2.54: por cada $1 perdido, gana $2.54 en promedio.",
        "Métricas",
        "Calidad del sistema",
    ),
    (
        "Prop Firm",
        "Empresa de Fondeo",
        "Empresa que te da capital para operar a cambio de compartir ganancias. "
        "Apex Trader Funding es la más popular en NQ/MNQ.",
        "Contexto",
        "Fuente de capital",
    ),
    (
        "Pullback",
        "Pullback / Retroceso",
        "Movimiento temporal contra la tendencia principal antes de continuar. "
        "Ejemplo: NQ sube de 19,000 a 19,200, retrocede a 19,150 (pullback), luego sigue a 19,400.",
        "FirstPullback",
        "Entrada de continuación",
    ),
    (
        "RSI",
        "Relative Strength Index",
        "Mide si el mercado está sobrecomprado (>70) o sobrevendido (<30) de 0 a 100. "
        "RSI 28 en NQ = posible rebote. RSI 72 = posible caída.",
        "TechnicalAgent",
        "Señal de extremos",
    ),
    (
        "RTH",
        "Regular Trading Hours",
        "Horario regular de mercado: 9:30am - 4:00pm ET. "
        "Es donde ocurre el 80% del volumen del NQ. Las estrategias de ATLAS funcionan mejor en RTH.",
        "Todas",
        "Horario",
    ),
    (
        "Rollover",
        "Rollover de contratos",
        "Cada trimestre los contratos de futuros vencen y hay que cambiar al siguiente. "
        "NQ vence en marzo, junio, septiembre y diciembre.",
        "Contexto",
        "Gestión de contratos",
    ),
    (
        "SELL",
        "Señal de Venta",
        "El sistema detecta condiciones para vender (ir corto). "
        "Ganas si el precio baja. En MNQ: cada punto bajado vale $2.",
        "SignalAgent",
        "Dirección de operación",
    ),
    (
        "Sesión",
        "Sesión de mercado",
        "Período del día con características distintas. "
        "Pre-market (4am-9:30am ET), RTH (9:30am-4pm ET), After-hours (4pm-8pm ET). "
        "ATLAS es más activo durante RTH.",
        "Todas",
        "Período de trading",
    ),
    (
        "Slippage",
        "Slippage / Deslizamiento",
        "Diferencia entre el precio esperado de ejecución y el real. "
        "En NQ líquido durante RTH el slippage es mínimo (1-2 ticks = $0.50-$1).",
        "Contexto",
        "Costo de ejecución",
    ),
    (
        "SMA",
        "Media Móvil Simple",
        "Promedio aritmético del precio en N períodos. "
        "SMA 50 del NQ: promedio de los últimos 50 cierres. Actúa como soporte/resistencia dinámico.",
        "TechnicalAgent",
        "Tendencia",
    ),
    (
        "Soporte",
        "Soporte",
        "Nivel de precio donde la caída tiende a detenerse porque hay compradores. "
        "El NQ encontró soporte en 19,000 tres veces en el último mes.",
        "SupplyDemand",
        "Nivel clave",
    ),
    (
        "Spread",
        "Spread Bid-Ask",
        "Diferencia entre el mejor precio de compra (bid) y venta (ask). "
        "En NQ el spread es de 1 tick ($12.50). En MNQ: 1 tick = $0.50.",
        "Contexto",
        "Costo implícito",
    ),
    (
        "Stop Loss",
        "Stop Loss",
        "Orden automática que cierra la operación si el precio va en tu contra X puntos. "
        "Stop en 19,000 significa: si el precio cae a 19,000, cierra automáticamente.",
        "RiskAgent",
        "Gestión de riesgo",
    ),
    (
        "Supply Zone",
        "Zona de Oferta",
        "Nivel donde vendedores institucionales entraron masivamente. "
        "Si el NQ sube hasta 20,200 (zona de oferta) y rechaza, es señal de venta.",
        "SupplyDemand",
        "Entrada de venta",
    ),
    (
        "Take Profit",
        "Take Profit",
        "Nivel donde cierras la operación con ganancia. "
        "Take en 19,200 significa: si el precio sube a 19,200, toma las ganancias.",
        "RiskAgent",
        "Objetivo de ganancia",
    ),
    (
        "Tendencia",
        "Tendencia",
        "Dirección sostenida del precio en el tiempo. "
        "NQ en tendencia alcista: máximos y mínimos cada vez más altos. "
        "Tendencia bajista: máximos y mínimos cada vez más bajos.",
        "EMA, SignalAgent",
        "Contexto de mercado",
    ),
    (
        "Tick",
        "Tick",
        "Mínimo movimiento de precio. En NQ/MNQ: 0.25 puntos = 1 tick. "
        "Stop de 20 ticks = 5 puntos = $10 en MNQ o $100 en NQ.",
        "Todas",
        "Unidad de precio",
    ),
    (
        "VWAP",
        "VWAP",
        "Volume Weighted Average Price — precio promedio ponderado por volumen del día. "
        "Si NQ está en 19,100 y el VWAP del día es 19,000, el precio está 100 puntos sobre el promedio.",
        "VWAP Strategy",
        "Precio de referencia",
    ),
    (
        "Win Rate",
        "Tasa de Acierto",
        "Porcentaje de operaciones ganadoras. "
        "Win rate 62% significa que de cada 10 operaciones, 6 terminan en ganancia. "
        "VWAP tiene el mejor win rate: 62.33% en backtesting.",
        "Métricas",
        "Rendimiento",
    ),
    (
        "Sobrecomprado",
        "Sobrecomprado",
        "El precio subió demasiado rápido y puede corregir. RSI > 70 = sobrecomprado. "
        "No significa que baje inmediatamente — puede seguir subiendo en tendencias fuertes.",
        "TechnicalAgent",
        "Condición extrema",
    ),
    (
        "Sobrevendido",
        "Sobrevendido",
        "El precio bajó demasiado rápido y puede rebotar. RSI < 30 = sobrevendido. "
        "Señal de posible compra cuando se combina con zona de demanda.",
        "TechnicalAgent",
        "Condición extrema",
    ),
    (
        "Rango",
        "Mercado en Rango",
        "El precio oscila entre un soporte y una resistencia sin dirección clara. "
        "NQ en rango: lleva 3 días entre 19,000 y 19,300. VWAP funciona mejor en rango.",
        "Contexto",
        "Régimen de mercado",
    ),
    (
        "Apex",
        "Apex Trader Funding",
        "Empresa de prop trading popular entre traders de futuros NQ/MNQ. "
        "Ofrece cuentas de evaluación: si pasas los objetivos, te dan capital real para operar.",
        "Contexto",
        "Fuente de capital",
    ),
]


# ── Helpers de datos ──────────────────────────────────────────────────────────


def _tournament_data() -> dict:
    if not TOURNAMENT_PATH.exists():
        return {}
    with open(TOURNAMENT_PATH) as f:
        return json.load(f)


def _stats_backtest(nombre: str, tournament: dict) -> dict | None:
    for s in tournament.get("strategies", []):
        if s["strategy"] == nombre:
            return s
    return None


def _ops_reales_estrategia(nombre: str, n: int = 10):
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, fecha_apertura, precio_entrada, precio_salida, pnl, "
            "motivo_cierre, contexto_mercado "
            "FROM trades WHERE estrategia_principal=? "
            "AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_cierre DESC LIMIT ?",
            (nombre, n),
        ).fetchall()
    return rows


def _ops_usuario_reales() -> list:
    with connect() as conn:
        return conn.execute(
            "SELECT id, fecha_apertura, fecha_cierre, direccion, "
            "precio_entrada, precio_salida, pnl, motivo_cierre, "
            "estrategia_principal, stop, take "
            "FROM trades WHERE (autonoma IS NULL OR autonoma=0) "
            "AND (simulado IS NULL OR simulado=0) "
            "AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL "
            "ORDER BY fecha_apertura ASC"
        ).fetchall()


def _badge(stats: dict | None, ganadora: str, nombre: str) -> str:
    if nombre == ganadora:
        return "🏆 Mejor estrategia"
    if not stats:
        return "⚪ Sin datos"
    pf = stats.get("profit_factor", 0)
    wr = stats.get("win_rate", 0)
    if pf >= 1.3 and wr >= 45:
        return "✅ Rentable"
    if pf >= 1.0:
        return "⚠️ Marginal"
    return "❌ Descartada"


# ── Sub-sección 1: Biblioteca de estrategias ──────────────────────────────────


def _render_biblioteca():
    tournament = _tournament_data()
    ganadora = tournament.get("ganadora", "VWAP")

    nombres = list(ESTRATEGIAS_INFO.keys())
    sel = st.selectbox(
        "Selecciona una estrategia",
        nombres,
        format_func=lambda n: f"{ESTRATEGIAS_INFO[n]['emoji']} {ESTRATEGIAS_INFO[n]['titulo']}",
    )

    info = ESTRATEGIAS_INFO[sel]
    stats = _stats_backtest(sel, tournament)
    badge = _badge(stats, ganadora, sel)

    # Encabezado
    st.markdown(f"## {info['emoji']} {info['titulo']}")
    st.markdown(f"**{badge}**")

    c1, c2, c3, c4 = st.columns(4)
    if stats:
        c1.metric("Win rate (backtest)", f"{stats['win_rate']:.1f}%")
        c2.metric("Profit Factor", f"{stats['profit_factor']:.2f}")
        c3.metric("PnL backtest", f"${stats['pnl_total']:+,.0f}")
        c4.metric("Ops backtest", stats["n_ops"])
    else:
        st.info("Sin datos de backtesting para esta estrategia.")

    # Stats reales de ATLAS
    ops_reales = _ops_reales_estrategia(sel, 50)
    if ops_reales:
        pnls_r = [float(r[4] or 0) for r in ops_reales]
        wins_r = sum(1 for p in pnls_r if p > 0)
        wr_r = wins_r / len(pnls_r) * 100
        pnl_r = sum(pnls_r)
        rc1, rc2, rc3 = st.columns(3)
        rc1.metric(
            "Win rate real (ATLAS)",
            f"{wr_r:.1f}%",
            delta=f"{wr_r - stats['win_rate']:.1f}%" if stats else None,
        )
        rc2.metric("PnL real (ATLAS)", f"${pnl_r:+,.2f}")
        rc3.metric("Ops reales", len(ops_reales))

    st.divider()

    # Explicación
    tab_exp, tab_ej, tab_vis = st.tabs(["📚 Explicación", "🔍 Ejemplos reales", "📊 Visual"])

    with tab_exp:
        st.markdown("### ¿Qué es y cómo funciona?")
        st.markdown(info["que_es"])
        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown("### ✅ ¿Cuándo funciona mejor?")
            st.markdown(info["cuando_funciona"])
        with col_b:
            st.markdown("### ❌ ¿Cuándo NO funciona?")
            st.markdown(info["cuando_no"])
        st.markdown("### 🤔 ¿Por qué el NQ responde a esta estrategia?")
        st.markdown(info["por_que_nq"])

    with tab_ej:
        if not ops_reales:
            st.info("ATLAS aún no tiene operaciones reales con esta estrategia.")
        else:
            ganadoras = [r for r in ops_reales if float(r[4] or 0) > 0][:5]
            perdedoras = [r for r in ops_reales if float(r[4] or 0) <= 0][:5]

            col_g, col_p = st.columns(2)
            with col_g:
                st.markdown("#### ✅ Últimas ganadoras")
                for r in ganadoras:
                    pnl = float(r[4] or 0)
                    st.success(
                        f"**#{r[0]}** | {(r[1] or '')[:16]}  \n"
                        f"Entrada: {float(r[2] or 0):,.2f} → {float(r[3] or 0):,.2f}  \n"
                        f"PnL: **${pnl:+.2f}**"
                    )
            with col_p:
                st.markdown("#### ❌ Últimas perdedoras")
                for r in perdedoras:
                    pnl = float(r[4] or 0)
                    ctx = (r[6] or "")[:80]
                    st.error(
                        f"**#{r[0]}** | {(r[1] or '')[:16]}  \n"
                        f"Entrada: {float(r[2] or 0):,.2f} → {float(r[3] or 0):,.2f}  \n"
                        f"PnL: **${pnl:+.2f}**" + (f"  \n_{ctx}_" if ctx else "")
                    )

        # Replay
        st.markdown("---")
        st.markdown("#### ▶ Replay de operación")
        from core.replay_engine import listar_trades_con_replay, replay_trade

        trades_replay = [t for t in listar_trades_con_replay(50) if (t["estrategia"] or "") == sel]
        if not trades_replay:
            st.caption("No hay operaciones con esta estrategia para reproducir.")
        else:
            opciones = {
                f"#{t['id']} | {(t['apertura'] or '')[:16]} | "
                f"{t['dir']} | ${float(t['pnl'] or 0):+.2f} | {t['motivo'] or '—'}": t["id"]
                for t in trades_replay
            }
            sel_replay = st.selectbox("Operación a reproducir", list(opciones.keys()))
            if st.button("▶ Reproducir", key=f"replay_{sel}"):
                tid = opciones[sel_replay]
                with st.spinner("Cargando frames..."):
                    data = replay_trade(tid)
                if "error" in data:
                    st.error(data["error"])
                else:
                    frames = data["frames"]
                    if not frames:
                        st.warning("Sin velas en DB para este período.")
                    else:
                        st.session_state[f"replay_frames_{sel}"] = frames
                        st.session_state[f"replay_idx_{sel}"] = 0
                        st.session_state[f"replay_trade_{sel}"] = data["trade"]

            key_frames = f"replay_frames_{sel}"
            key_idx = f"replay_idx_{sel}"
            key_trade = f"replay_trade_{sel}"

            if key_frames in st.session_state:
                frames = st.session_state[key_frames]
                idx = st.session_state.get(key_idx, 0)
                trade_rep = st.session_state.get(key_trade, {})
                total = len(frames)

                frame = frames[idx]
                vela = frame["vela"]

                st.markdown(f"**Frame {idx + 1}/{total}** — `{vela['ts'][:16]}`")

                col_v, col_a = st.columns([3, 2])
                with col_v:
                    fig_r = go.Figure(
                        go.Candlestick(
                            x=[vela["ts"]],
                            open=[vela["open"]],
                            high=[vela["high"]],
                            low=[vela["low"]],
                            close=[vela["close"]],
                        )
                    )
                    if trade_rep.get("stop"):
                        fig_r.add_hline(
                            y=float(trade_rep["stop"]),
                            line_color="red",
                            line_dash="dash",
                            annotation_text="Stop",
                        )
                    if trade_rep.get("take"):
                        fig_r.add_hline(
                            y=float(trade_rep["take"]),
                            line_color="green",
                            line_dash="dash",
                            annotation_text="Take",
                        )
                    fig_r.update_layout(
                        height=200,
                        template="plotly_dark",
                        margin=dict(l=5, r=5, t=5, b=5),
                        xaxis_rangeslider_visible=False,
                    )
                    st.plotly_chart(fig_r, use_container_width=True)

                with col_a:
                    pnl_f = frame["pnl_flotante"]
                    if pnl_f >= 0:
                        st.success(f"PnL flotante: **${pnl_f:+.2f}**")
                    else:
                        st.error(f"PnL flotante: **${pnl_f:+.2f}**")
                    for out in frame["outputs"]:
                        st.caption(
                            f"**{out['agente']}**: {out['output'].get('explicacion', '')[:100]}"
                        )

                b1, b2, b3 = st.columns(3)
                with b1:
                    if st.button("⏪ Anterior", key=f"prev_{sel}") and idx > 0:
                        st.session_state[key_idx] = idx - 1
                        st.rerun()
                with b2:
                    st.markdown(f"`{idx + 1} / {total}`")
                with b3:
                    if st.button("⏭ Siguiente", key=f"next_{sel}") and idx < total - 1:
                        st.session_state[key_idx] = idx + 1
                        st.rerun()

    with tab_vis:
        ops_all = _ops_reales_estrategia(sel, 200)
        if not ops_all:
            st.info("Sin operaciones reales para visualizar.")
        else:
            pnls = [float(r[4] or 0) for r in ops_all]
            fechas = [r[1] for r in ops_all]

            fig_eq = go.Figure()
            fig_eq.add_trace(
                go.Scatter(
                    x=fechas,
                    y=[sum(pnls[: i + 1]) for i in range(len(pnls))],
                    mode="lines+markers",
                    name="Equity",
                    line=dict(color="royalblue", width=2),
                )
            )
            fig_eq.update_layout(
                height=200, template="plotly_dark", margin=dict(l=5, r=5, t=10, b=5)
            )
            st.plotly_chart(fig_eq, use_container_width=True)

            fig_hist = go.Figure(
                go.Histogram(
                    x=pnls,
                    nbinsx=20,
                    marker_color=["limegreen" if p > 0 else "crimson" for p in pnls],
                )
            )
            fig_hist.update_layout(
                height=180,
                template="plotly_dark",
                xaxis_title="PnL ($)",
                yaxis_title="Frecuencia",
                margin=dict(l=5, r=5, t=10, b=5),
            )
            st.plotly_chart(fig_hist, use_container_width=True)

            if stats and stats.get("best_month"):
                bm = stats["best_month"]
                wm = stats["worst_month"]
                mb1, mb2 = st.columns(2)
                mb1.metric("Mejor mes (backtest)", f"{bm['month']}", f"${bm['pnl']:+,.0f}")
                mb2.metric("Peor mes (backtest)", f"{wm['month']}", f"${wm['pnl']:+,.0f}")


# ── Sub-sección 2: Lección del día ────────────────────────────────────────────


def _render_leccion_dia():
    lesson = obtener_lesson_reciente()

    col_gen, _ = st.columns([2, 1])
    with col_gen:
        if st.button("🔄 Generar lección ahora", type="primary"):
            with st.spinner("Analizando la sesión de hoy..."):
                from core.lesson_generator import generate_daily_lesson

                generate_daily_lesson()
            st.rerun()

    if not lesson:
        st.info(
            "No hay lección generada aún. "
            "Haz clic en **Generar lección ahora** o espera a que el motor "
            "la genere automáticamente después de las 3pm Colombia."
        )

        # Lección teórica de fin de semana: estrategia con peor rendimiento
        tournament = _tournament_data()
        if tournament:
            peor = min(
                tournament.get("strategies", []),
                key=lambda s: s.get("profit_factor", 99),
                default=None,
            )
            if peor:
                nombre = peor["strategy"]
                st.divider()
                st.subheader(f"📖 Lección teórica: {nombre}")
                info = ESTRATEGIAS_INFO.get(nombre, {})
                if info:
                    st.markdown("**¿Por qué mejorar esta estrategia?**")
                    st.markdown(info.get("cuando_no", "—"))
                    st.markdown("**¿Cómo puede mejorar?**")
                    st.markdown(info.get("cuando_funciona", "—"))
        return

    st.markdown(f"### 📖 Lección del {lesson['fecha']}")

    with st.container(border=True):
        c1, c2, c3 = st.columns(3)
        c1.metric("Régimen del día", lesson["regimen"] or "—")
        c2.metric("Estrategia activa", lesson["estrategia"] or "—")
        generado = (lesson.get("generado_en") or "")[:16]
        c3.metric("Generada", generado or "—")

    contenido = lesson.get("contenido", {})

    with st.container(border=True):
        st.markdown("**📊 Resumen de la sesión**")
        st.markdown(f"- Operaciones totales: **{contenido.get('trades_hoy', 0)}**")
        if contenido.get("mejor_trade"):
            st.markdown(f"- Mejor operación: `{contenido['mejor_trade']}`")
        if contenido.get("peor_trade"):
            st.markdown(f"- Peor operación: `{contenido['peor_trade']}`")
        if contenido.get("actividad_count"):
            st.markdown(f"- Eventos de actividad: **{contenido['actividad_count']}**")

    if lesson.get("patron"):
        with st.container(border=True):
            st.markdown("**🔍 Patrón detectado**")
            st.info(lesson["patron"])

    if lesson.get("tarea"):
        with st.container(border=True):
            st.markdown("**📝 Tarea para mañana**")
            st.success(lesson["tarea"])


# ── Sub-sección 3: Mi perfil de trader ───────────────────────────────────────


def _render_perfil():
    col_an, _ = st.columns([2, 1])
    with col_an:
        if st.button("🔄 Actualizar mi perfil", type="primary"):
            with st.spinner("Analizando tus operaciones..."):
                from core.lesson_generator import analyze_trader_profile

                analyze_trader_profile()
            st.rerun()

    profile = obtener_trader_profile()
    ops_usuario = _ops_usuario_reales()

    # Stats en tiempo real del usuario
    total = len(ops_usuario)
    with connect() as conn:
        atlas_rows = conn.execute(
            "SELECT pnl FROM trades WHERE autonoma=1 AND fecha_cierre IS NOT NULL AND pnl IS NOT NULL"
        ).fetchall()
    atlas_pnl = sum(float(r[0]) for r in atlas_rows)
    atlas_wins = sum(1 for r in atlas_rows if float(r[0]) > 0)
    atlas_wr = (atlas_wins / len(atlas_rows) * 100) if atlas_rows else 0

    if total == 0 and not profile:
        st.info(
            "Aún no tienes operaciones manuales registradas. "
            "Registra operaciones en la pestaña 📝 Mis Operaciones para ver tu perfil."
        )

        # Mostrar stats de ATLAS como referencia
        if atlas_rows:
            st.divider()
            st.subheader("📊 Referencia — rendimiento de ATLAS")
            a1, a2, a3 = st.columns(3)
            a1.metric("Ops ATLAS", len(atlas_rows))
            a2.metric("Win rate ATLAS", f"{atlas_wr:.1f}%")
            a3.metric("PnL ATLAS", f"${atlas_pnl:+,.2f}")
        return

    # Métricas comparativas
    st.subheader("📊 Tu rendimiento vs ATLAS")
    user_pnl = sum(float(r[6] or 0) for r in ops_usuario) if ops_usuario else 0
    user_wins = sum(1 for r in ops_usuario if float(r[6] or 0) > 0)
    user_wr = (user_wins / total * 100) if total > 0 else 0

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**👤 Tú (operaciones manuales)**")
        u1, u2, u3 = st.columns(3)
        u1.metric("Operaciones", total)
        u2.metric("Win rate", f"{user_wr:.1f}%")
        u3.metric("PnL total", f"${user_pnl:+,.2f}")
    with col2:
        st.markdown("**🤖 ATLAS (autónomo)**")
        a1, a2, a3 = st.columns(3)
        a1.metric("Operaciones", len(atlas_rows))
        a2.metric(
            "Win rate",
            f"{atlas_wr:.1f}%",
            delta=f"{atlas_wr - user_wr:+.1f}%" if total > 0 else None,
        )
        a3.metric(
            "PnL total",
            f"${atlas_pnl:+,.2f}",
            delta=f"${atlas_pnl - user_pnl:+.2f}" if total > 0 else None,
        )

    st.divider()

    if profile:
        col_f, col_m = st.columns(2)
        with col_f:
            st.markdown("### 💪 Tus fortalezas")
            for f in profile.get("fortalezas", []):
                st.success(f)
        with col_m:
            st.markdown("### 🎯 Áreas de mejora")
            for m in profile.get("mejoras", []):
                st.warning(m)

        st.divider()
        rec_est = profile.get("estrategia_rec", "—")
        rec_hor = profile.get("horario_rec", "—")
        with st.container(border=True):
            st.markdown("### 🏆 Recomendaciones personalizadas")
            rc1, rc2 = st.columns(2)
            rc1.metric("Estrategia recomendada para ti", rec_est)
            rc2.metric("Horario óptimo detectado", rec_hor)
            fecha_an = (profile.get("fecha") or "")[:16]
            st.caption(f"Último análisis: {fecha_an}")
    else:
        st.info("Haz clic en **Actualizar mi perfil** para generar tu análisis.")


# ── Sub-sección 4: Glosario ───────────────────────────────────────────────────


def _render_glosario():
    busqueda = st.text_input(
        "🔍 Buscar término",
        placeholder="Ej: VWAP, drawdown, tick...",
    ).lower()

    # Cargar último output de agentes para contexto en vivo
    def _ctx_agente(nombre: str) -> str:
        with connect() as conn:
            row = conn.execute(
                "SELECT output_json, timestamp FROM agent_outputs "
                "WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                (nombre,),
            ).fetchone()
        if not row:
            return ""
        try:
            data = json.loads(row[0])
            ts = row[1][:16]
            # Extraer un dato relevante
            if "rsi" in data:
                return f"RSI = {data['rsi']} (hace unos minutos)"
            if "probabilidad_subida" in data:
                return f"Prob. subida = {data['probabilidad_subida']:.1%} ({ts})"
            if "stop_loss" in data:
                return f"Stop = {data['stop_loss']:,.2f} ({ts})"
        except Exception:
            pass
        return ""

    filtrados = [
        t
        for t in GLOSARIO
        if (
            not busqueda
            or busqueda in t[0].lower()
            or busqueda in t[1].lower()
            or busqueda in t[2].lower()
        )
    ]

    st.caption(f"{len(filtrados)} términos encontrados")

    for termino, nombre_es, definicion, estrategia, uso in filtrados:
        with st.expander(f"**{termino}** — {nombre_es}"):
            st.markdown(definicion)
            col_a, col_b = st.columns(2)
            col_a.caption(f"**Estrategia que más lo usa:** {estrategia}")
            col_b.caption(f"**Uso en ATLAS:** {uso}")
            # Contexto en vivo si aplica
            ctx_live = ""
            if termino == "RSI":
                ctx_live = _ctx_agente("TechnicalAgent")
            elif termino in ("LSTM", "Probabilidad"):
                ctx_live = _ctx_agente("PredictionAgent")
            elif termino in ("Stop Loss", "ATR", "Drawdown"):
                ctx_live = _ctx_agente("RiskAgent")
            if ctx_live:
                st.info(f"En este momento: {ctx_live}")


# ── Entry point ───────────────────────────────────────────────────────────────


def render_atlas_profesor():
    st.header("🎓 ATLAS Profesor")
    st.caption("Aprende trading con tus propias operaciones como referencia.")

    tab_bib, tab_lec, tab_per, tab_glos = st.tabs(
        [
            "📚 Biblioteca de estrategias",
            "📖 Lección del día",
            "👤 Mi perfil de trader",
            "📝 Glosario interactivo",
        ]
    )

    with tab_bib:
        _render_biblioteca()

    with tab_lec:
        _render_leccion_dia()

    with tab_per:
        _render_perfil()

    with tab_glos:
        _render_glosario()
