"""Escuela del Profesor — mentoría estructurada desde cero (modo mentor).

El Profesor en tiempo real coachea a quien YA está mirando el mercado; la Escuela
cubre el tramo anterior: te lleva de "no sé nada de trading" a la práctica
deliberada, lección a lección, usando la evidencia REAL que ATLAS acumuló
(costos medidos, backtests de 8 años, fricciones del learning loop) como material
de enseñanza. El mentor es honesto por diseño: enseña proceso y contexto,
NUNCA te dice "compra" ni promete rentabilidad.

Qué la hace mentoría y no un PDF:
  - Progresión gateada: las lecciones de práctica se completan con TAREAS
    VERIFICADAS contra tus datos reales (tabla decisiones_profesor, artefactos
    del harness) — no con "marcar como leído".
  - El material apunta a los artefactos vivos del sistema (tu reporte semanal,
    tu currículo de habilidades, los patrones validados) para que la teoría y
    tu práctica sean el mismo mundo.

Estado en DB (tabla escuela_progreso), espejo humano en el vault
(Profesor/escuela.md). CLI: via `python -m core.escuela [progreso|completar]`
o el Profesor (`--escuela`, `--escuela-completar`, `--escuela-progreso`) o los
botones de la app de escritorio.
"""

import glob as _glob
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# ATLAS_HOME: apunta al repo con los datos vivos cuando va empaquetada (.exe). Sin ella, igual.
BASE = Path(os.environ.get("ATLAS_HOME") or Path(__file__).parent.parent)
sys.path.insert(0, str(BASE))

from data.db import connect  # noqa: E402

VAULT_ESCUELA = Path("C:/ATLAS-Knowledge/Profesor/escuela.md")


@dataclass(frozen=True)
class Leccion:
    id: str
    modulo: str
    titulo: str
    cuerpo: str
    tarea: str | None = None  # qué debe hacer el alumno para completarla
    verificacion: str | None = None  # clave en VERIFICACIONES (None = teórica)


# ── Verificaciones automáticas (contra los datos reales del alumno) ──────────


def _contar_decisiones_humanas(where_extra: str = "", usuario_id: int = 0) -> int:
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT COUNT(1) FROM decisiones_profesor "
                f"WHERE COALESCE(autor,'humano')='humano' AND COALESCE(usuario_id,0)=? "
                f"{where_extra}",
                (usuario_id,),
            ).fetchone()
            return int(row[0] or 0)
    except Exception:
        return 0


def _v_decision_registrada(usuario_id: int = 0) -> tuple[bool, str]:
    n = _contar_decisiones_humanas(usuario_id=usuario_id)
    if n >= 1:
        return True, f"Verificado: tienes {n} decisión(es) registrada(s)."
    return False, (
        "Aún no hay ninguna decisión tuya en el diario. Regístrala desde la app "
        "(campo de tesis + botón Evaluar) o con: python -m core.profesor_tiempo_real "
        '--evaluar BUY "tu tesis en una frase"'
    )


def _v_decision_completa(usuario_id: int = 0) -> tuple[bool, str]:
    n = _contar_decisiones_humanas(
        "AND invalidacion IS NOT NULL AND objetivo IS NOT NULL", usuario_id=usuario_id
    )
    if n >= 1:
        return True, f"Verificado: {n} decisión(es) con stop y objetivo declarados."
    return False, (
        "Ninguna decisión tuya declara stop (invalidación) Y objetivo. Registra la "
        'próxima con ambos: --evaluar BUY "tesis" --stop 29350 --target 29500 '
        "(en la app: los campos stop/objetivo)."
    )


def _v_decision_revisada(usuario_id: int = 0) -> tuple[bool, str]:
    n = _contar_decisiones_humanas("AND resultado IS NOT NULL", usuario_id=usuario_id)
    if n >= 1:
        return True, f"Verificado: el learning loop ya revisó {n} decisión(es) tuya(s)."
    return False, (
        "Ninguna decisión tuya fue revisada aún contra el mercado. Deja pasar unas "
        "horas tras registrarla (el loop la revisa solo) o fuerza la revisión: "
        "python -m core.profesor_tiempo_real --revisar"
    )


def _v_tres_decisiones(usuario_id: int = 0) -> tuple[bool, str]:
    n = _contar_decisiones_humanas(usuario_id=usuario_id)
    if n >= 3:
        return True, f"Verificado: {n} decisiones registradas."
    return False, (
        f"Llevas {n}/3 decisiones registradas. La práctica deliberada es volumen "
        "con intención: registra tu lectura aunque decidas NO operar."
    )


def _v_disciplina_fondeada(usuario_id: int = 0) -> tuple[bool, str]:
    """Simulacro de disciplina para cuenta fondeada, medido en TU diario:
    ≥10 decisiones revisadas, ≥80% con stop declarado y ningún día con >3
    decisiones (el sobreoperar es lo primero que mata una evaluación)."""
    try:
        with connect() as conn:
            tot, rev, con_stop = conn.execute(
                "SELECT COUNT(1), SUM(CASE WHEN resultado IS NOT NULL THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN invalidacion IS NOT NULL THEN 1 ELSE 0 END) "
                "FROM decisiones_profesor WHERE COALESCE(autor,'humano')='humano' "
                "AND COALESCE(usuario_id,0)=?",
                (usuario_id,),
            ).fetchone()
            fila = conn.execute(
                "SELECT MAX(c) FROM (SELECT COUNT(1) c FROM decisiones_profesor "
                "WHERE COALESCE(autor,'humano')='humano' AND COALESCE(usuario_id,0)=? "
                "GROUP BY substr(ts_utc,1,10))",
                (usuario_id,),
            ).fetchone()
    except Exception:
        return False, "No pude leer tu diario (¿DB accesible?)."
    tot, rev, con_stop = int(tot or 0), int(rev or 0), int(con_stop or 0)
    max_dia = int(fila[0] or 0)
    faltas = []
    if rev < 10:
        faltas.append(f"decisiones revisadas {rev}/10")
    if tot and con_stop / tot < 0.8:
        faltas.append(f"solo {con_stop}/{tot} con stop declarado (mínimo 80%)")
    if max_dia > 3:
        faltas.append(f"hubo un día con {max_dia} decisiones (máximo 3 — anti-sobreoperar)")
    if not faltas:
        return True, (
            f"Verificado: {rev} decisiones revisadas, {con_stop}/{tot} con stop, "
            f"máx {max_dia}/día. Disciplina de evaluación demostrada en paper."
        )
    return False, "Simulacro incompleto — " + "; ".join(faltas) + "."


def _v_idea_validada(usuario_id: int = 0) -> tuple[bool, str]:
    # El harness es del dueño (global): esta compuerta es compartida.
    archivos = _glob.glob(str(BASE / "storage" / "validar_idea_*.json"))
    if archivos:
        return True, f"Verificado: {len(archivos)} idea(s) pasadas por el harness."
    return False, (
        "Aún no pasaste ninguna idea por el harness. Formula una intuición como "
        "filtro y examínala: python -m core.profesor_tiempo_real --validar "
        '"mi idea" --vsetup vwap --vlado BUY (o --vdias, --vrango-min...)'
    )


VERIFICACIONES = {
    "decision_registrada": _v_decision_registrada,
    "decision_completa": _v_decision_completa,
    "decision_revisada": _v_decision_revisada,
    "tres_decisiones": _v_tres_decisiones,
    "idea_validada": _v_idea_validada,
    "disciplina_fondeada": _v_disciplina_fondeada,
}


# ── El currículo de mentoría ─────────────────────────────────────────────────

LECCIONES: list[Leccion] = [
    # ── Módulo 0 — El terreno de juego ──
    Leccion(
        id="0.1-que-es-nq",
        modulo="M0 · El terreno de juego",
        titulo="Qué es el NQ (y por qué practicamos con el MNQ)",
        cuerpo=(
            "El NQ es el futuro del Nasdaq-100: un contrato para comprar o vender el "
            "índice a un precio pactado. No compras acciones; apuestas al MOVIMIENTO "
            "del índice, al alza (largo/BUY) o a la baja (corto/SELL).\n\n"
            "Lo que cambia todo es el apalancamiento. En el MNQ (la versión micro, "
            "con la que trabaja ATLAS) cada punto del índice vale $2, y el tick mínimo "
            "(0.25 pts) vale $0.50. Un movimiento normal de una mañana — 100 puntos — "
            "son $200 por contrato, con un margen de unos pocos miles. Eso corta en "
            "ambos sentidos: el apalancamiento no te hace ganar más, te hace llegar "
            "más rápido a las consecuencias de tus decisiones.\n\n"
            "Por eso TODA tu práctica será en paper (simulado) hasta cruzar compuertas "
            "objetivas — igual que el propio motor de ATLAS, que opera una cuenta "
            "paper y no toca dinero real. Regla de la casa: el mercado no sabe que "
            "existes; solo administra tu riesgo."
        ),
    ),
    Leccion(
        id="0.2-el-costo",
        modulo="M0 · El terreno de juego",
        titulo="Nada es gratis: costos y expectativa",
        cuerpo=(
            "Cada operación paga peaje: comisión + slippage (la diferencia entre el "
            "precio que quieres y el que te dan). En el MNQ, ATLAS lo mide en ~$3 por "
            "ida y vuelta = 1.5 puntos. Parece poco; no lo es: si tu acierto promedio "
            "es pequeño, el peaje se lo come.\n\n"
            "De ahí la única fórmula que te pido memorizar — la expectativa:\n"
            "  E = (prob. de ganar × ganancia media) − (prob. de perder × pérdida media) − costos\n\n"
            "Si E ≤ 0, ninguna disciplina te salva: estás pagando por jugar. Todo el "
            "harness de ATLAS existe para estimar E con honestidad ANTES de creerse "
            "una idea. Dato humillante y real de este proyecto: el motor, con 8 años "
            "de datos y decenas de reglas, dio profit factor ~1.02 bruto — "
            "indistinguible de cero tras costos. Esa es la vara: casi todo lo que "
            "parece funcionar, no funciona una vez que restas el peaje."
        ),
    ),
    Leccion(
        id="0.3-riesgo-de-ruina",
        modulo="M0 · El terreno de juego",
        titulo="Sobrevivir primero: el riesgo de ruina",
        cuerpo=(
            "Antes de aprender a ganar se aprende a NO desaparecer. Dos matemáticas "
            "que no perdonan:\n\n"
            "1) La asimetría de las pérdidas: perder 20% exige ganar 25% para volver; "
            "perder 50% exige ganar 100%. Los huecos profundos no se remontan con "
            "talento, se evitan con tamaño.\n\n"
            "2) Las rachas: con 45% de acierto, 5 pérdidas seguidas ocurren con "
            "normalidad estadística. Si cada pérdida es 5% de tu cuenta, una racha "
            "normal te quita un cuarto del capital y toda la cabeza.\n\n"
            "Regla operativa: arriesga ~1% de la cuenta por operación (nunca >2%). "
            "El motor de ATLAS lo tiene cableado como límites duros (pérdida diaria "
            "máxima, circuit breaker que lo apaga tras X pérdidas seguidas). Tú "
            "necesitas los mismos frenos, pero los tuyos son de papel y voluntad — "
            "por eso el Profesor te los recuerda en cada evaluación."
        ),
    ),
    # ── Módulo 1 — La mecánica ──
    Leccion(
        id="1.1-ordenes-y-stop",
        modulo="M1 · La mecánica",
        titulo="Órdenes y el stop innegociable",
        cuerpo=(
            "Tres órdenes bastan para operar:\n"
            "· MARKET: entra ya, al precio que haya (pagas slippage).\n"
            "· LIMIT: entra a tu precio o mejor (puede no ejecutarse).\n"
            "· STOP: orden dormida que se dispara si el precio cruza un nivel — es el "
            "freno de emergencia.\n\n"
            "El stop-loss se coloca AL ENTRAR, no después. No es una opinión sobre el "
            'mercado: es la respuesta anticipada a la pregunta "¿dónde queda '
            'demostrado que mi idea era falsa?". Si no sabes dónde va el stop, no '
            "tienes una idea: tienes una esperanza.\n\n"
            "Detalle del oficio que el Profesor te vigilará: el stop va del lado "
            "correcto (abajo si compras, arriba si vendes) y a una distancia que tu "
            'riesgo por operación permita — no donde "se ve bonito". El propio '
            "motor de ATLAS fue pescado por su profesor con un stop del lado "
            "equivocado; a ti te pasará también, y para eso está el diario."
        ),
    ),
    Leccion(
        id="1.2-rr-planeado",
        modulo="M1 · La mecánica",
        titulo="R:R — el precio de tu opinión, antes de entrar",
        cuerpo=(
            "R (riesgo) = distancia de tu entrada al stop. Recompensa = distancia al "
            "objetivo. El cociente recompensa:riesgo (R:R) se calcula ANTES de entrar, "
            "porque después ya no decides tú, decide tu cortisol.\n\n"
            "Con R:R 1:1 necesitas acertar >50% (más costos) solo para empatar. Con "
            "R:R 2:1 te basta ~35%. La gestión del riesgo compra el derecho a "
            "equivocarte a menudo — que es exactamente lo que va a pasar.\n\n"
            "Por eso el Profesor, cuando le propongas una operación, te pide tesis + "
            "invalidación (stop) + objetivo, y te calcula el R:R planeado. Y por eso "
            "el reporte semanal te mostrará tu R:R promedio: es de los pocos números "
            "de tu proceso que TÚ controlas al 100%, a diferencia del resultado."
        ),
    ),
    Leccion(
        id="1.3-tamano",
        modulo="M1 · La mecánica",
        titulo="Tamaño de posición: la única palanca segura",
        cuerpo=(
            "La fórmula del oficio:\n"
            "  contratos = (cuenta × %riesgo) / (distancia_al_stop_pts × $valor_punto)\n\n"
            "Ejemplo MNQ: cuenta de $10,000, riesgo 1% = $100. Stop a 25 pts × $2/pt "
            "= $50 por contrato → 2 contratos. Si el stop necesita estar a 60 pts, "
            "$120 > $100 → UN contrato o no operar. El tamaño se adapta al stop; "
            "jamás al revés (achicar el stop para meter más contratos es la receta "
            "clásica de la ruina).\n\n"
            "Matiz que ATLAS aprendió con datos: el motor ajusta su tamaño según el "
            "régimen del mercado (en tendencia alcista fuerte opera a mitad de "
            "tamaño, porque SUS números ahí eran malos). Lección transferible: el "
            "tamaño también puede escuchar al contexto — pero siempre hacia ABAJO "
            "del máximo que tu riesgo permite, nunca hacia arriba."
        ),
    ),
    # ── Módulo 2 — Leer el mercado ──
    Leccion(
        id="2.1-sesiones",
        modulo="M2 · Leer el mercado",
        titulo="El reloj del NQ: sesiones y horas",
        cuerpo=(
            "El NQ cotiza casi 23 horas, pero no todas valen lo mismo:\n"
            "· RTH (09:30–16:00 ET): la sesión de contado, donde está el volumen y "
            'el movimiento "de verdad".\n'
            "· Apertura (09:30–10:30): máxima energía y máximo ruido; ahí vive el "
            "rango de apertura (ORB) que ATLAS usa como setup de referencia.\n"
            "· Lunch (~12:00–13:30 ET): el mercado almuerza; rangos estrechos, "
            "trampas baratas. Operar aquí es pagar peaje por aburrimiento.\n"
            "· Cierre (15:00–16:00): vuelve el volumen y los movimientos de ajuste.\n\n"
            'Tu currículo de habilidades puntúa "estructura de sesión" exactamente '
            "por esto: la MISMA señal vale distinto a las 10:00 que a las 12:30. "
            "Cuando registres decisiones, el Profesor te marcará como fricción operar "
            "en horas muertas — no como prohibición, como dato sobre tu proceso."
        ),
    ),
    Leccion(
        id="2.2-regimen",
        modulo="M2 · Leer el mercado",
        titulo="Régimen: ¿tendencia o rango? (la pregunta previa a todas)",
        cuerpo=(
            'Antes de "¿compro o vendo?" va "¿QUÉ mercado es hoy?". ATLAS '
            "clasifica el régimen en vivo (RANGO_LATERAL, TENDENCIA_ALCISTA/BAJISTA "
            "y sus variantes fuertes) porque la estrategia correcta en un régimen es "
            "la incorrecta en el otro: en tendencia, los retrocesos son oportunidades "
            "y las reversiones una trampa; en rango, es al revés — los extremos se "
            "venden/compran y las rupturas suelen fallar.\n\n"
            "La evidencia interna del proyecto lo confirma por las malas: el motor "
            "perdía dinero sistemáticamente operando rupturas en régimen lateral, y "
            "hoy tiene ese caso bloqueado por datos. El coaching del Profesor te da "
            "el régimen actual en cada lectura — tu trabajo NO es adivinarlo mejor "
            "que él, es que tu tesis sea COHERENTE con él (o que expliques por qué "
            "hoy no)."
        ),
    ),
    Leccion(
        id="2.3-vwap-niveles",
        modulo="M2 · Leer el mercado",
        titulo="VWAP y niveles: dónde anclar una tesis",
        cuerpo=(
            "El VWAP es el precio promedio ponderado por volumen desde la apertura: "
            "la línea donde el participante promedio del día está empatado. Precio "
            "sobre VWAP = los compradores del día van ganando; bajo VWAP, los "
            "vendedores. Extensiones grandes lejos del VWAP tienden a visitar de "
            "vuelta la línea; los retrocesos al VWAP en tendencia son de los setups "
            "más viejos del intradía.\n\n"
            "Además del VWAP: máximo/mínimo del día anterior, el rango de apertura, "
            "números redondos. No son magia — son puntos donde hay MEMORIA y órdenes, "
            "y por eso reaccionan.\n\n"
            'Una tesis sin nivel de referencia ("veo que sube") es una emoción con '
            "palabras. El Profesor te lo marcará como fricción — y su currículo "
            'puntúa "anclaje en niveles" — porque el nivel es lo que te da stop e '
            "invalidación naturales. De hecho, el harness de ATLAS tiene el retroceso "
            "a VWAP como setup formal con 8 años de candidatos: tus ideas sobre VWAP "
            "se pueden EXAMINAR, no solo opinar."
        ),
    ),
    Leccion(
        id="2.4-multimarco",
        modulo="M2 · Leer el mercado",
        titulo="Tendencia multi-marco: no le pelees al mapa grande",
        cuerpo=(
            "El mercado se mueve en capas: la vela de 1 minuto es el oleaje, la de "
            "15 minutos la marea, la de 1 hora la corriente. ATLAS calcula las tres "
            "y el Profesor te las muestra en cada coaching.\n\n"
            "La regla del oficio: opera el marco corto A FAVOR del marco largo. "
            "Comprar un retroceso de 1m dentro de una tendencia alcista de 1h es "
            'remar con la corriente; vender "porque ya subió mucho" contra esa '
            "misma corriente es la fricción más cara del principiante — tan común "
            "que el reporte semanal del Profesor le dedica su propio contador "
            "(% de decisiones contra-tendencia).\n\n"
            "No es dogma: operar contra-tendencia se puede — con régimen que lo "
            "apoye, nivel claro y R:R mayor. Pero si tu diario muestra que la mitad "
            "de tus decisiones pelean contra el 1h, no tienes un estilo: tienes un "
            "reflejo. Los datos te lo dirán; para eso registramos."
        ),
    ),
    # ── Módulo 3 — El proceso ──
    Leccion(
        id="3.1-tesis",
        modulo="M3 · El proceso",
        titulo="La tesis: si no puedes decirla, no puedes operarla",
        cuerpo=(
            "Una tesis operable cabe en una frase y tiene tres partes: QUÉ ves "
            "(contexto/nivel), QUÉ esperas (dirección hacia dónde) y DÓNDE queda "
            'invalidada (el stop). "Rompe el rango de apertura con volumen y el 1h '
            'acompaña; invalida bajo 29,350" es una tesis. "Siento que sube" no.\n\n'
            "Escribirla ANTES de decidir hace dos cosas: te obliga a pensar en "
            "falsable (¿qué me demostraría que no?) y deja un registro que tu yo del "
            "viernes no puede reescribir. La memoria del trader es el peor testigo "
            "del mundo; el diario no negocia.\n\n"
            "TAREA — tu primera decisión real de alumno: mira el mercado (o el "
            "coaching de la app), formula UNA tesis y regístrala. No importa si es "
            "BUY, SELL o si decides no operar: importa que quede escrita. La Escuela "
            "verificará que existe en tu diario."
        ),
        tarea="Registra tu primera decisión con tesis en el diario del Profesor.",
        verificacion="decision_registrada",
    ),
    Leccion(
        id="3.2-decision-completa",
        modulo="M3 · El proceso",
        titulo="La decisión completa: tesis + stop + objetivo",
        cuerpo=(
            "Ya registraste una tesis. El siguiente nivel del oficio es que NINGUNA "
            "decisión entre al diario sin sus tres números: entrada implícita, "
            "invalidación (stop) y objetivo. Con esos tres, el Profesor calcula tu "
            "R:R planeado y el learning loop podrá medir después qué tan lejos llegó "
            'el mercado a tu favor y en contra (MFE/MAE) — el dato que separa "tuve '
            'razón" de "me pagaron por casualidad".\n\n'
            "Fíjate qué pasa cuando falta el objetivo: cualquier resultado parece "
            "aceptable, y sales por ansiedad, no por plan. Y cuando falta el stop, "
            'toda pérdida es "todavía puede volver". Los dos números faltantes son '
            "los dos agujeros por donde se escapa la disciplina.\n\n"
            "TAREA: registra una decisión declarando stop Y objetivo (en la app, los "
            "dos campos; en CLI, --stop y --target)."
        ),
        tarea="Registra una decisión con stop y objetivo declarados.",
        verificacion="decision_completa",
    ),
    Leccion(
        id="3.3-proceso-vs-resultado",
        modulo="M3 · El proceso",
        titulo="Proceso ≠ resultado: los cuatro cuadrantes",
        cuerpo=(
            "La trampa mental número uno del trading: juzgar la decisión por cómo "
            "salió. En un juego con azar, una buena decisión puede perder y una "
            "pésima puede ganar — y si premias los resultados, terminas entrenando "
            "tus peores hábitos con tus mejores rachas.\n\n"
            "Por eso el Profesor clasifica cada decisión revisada en cuatro "
            "cuadrantes: proceso bueno + ganó (✓ sólido), proceso malo + ganó "
            "(! suerte — el cuadrante más peligroso), proceso bueno + perdió "
            "(pérdida aceptable: así se ve pagar la varianza), proceso malo + "
            "perdió (fricción materializada: la que hay que atacar).\n\n"
            "El objetivo de TODO tu entrenamiento es mover decisiones hacia la "
            'columna de buen proceso — la columna de "ganó" no te obedece.\n\n'
            "TAREA: deja que el learning loop revise al menos una decisión tuya "
            "contra el mercado (ocurre solo unas horas después de registrarla, o "
            "fuérzalo con --revisar) y lee el veredicto de proceso que te devuelve."
        ),
        tarea="Ten al menos una decisión revisada por el learning loop.",
        verificacion="decision_revisada",
    ),
    # ── Módulo 4 — Práctica deliberada ──
    Leccion(
        id="4.1-rutina",
        modulo="M4 · Práctica deliberada",
        titulo="La rutina diaria con tu mentor",
        cuerpo=(
            "El talento en trading es una rutina aburrida ejecutada muchas veces. "
            "La tuya, con las piezas que ya conoces:\n\n"
            "1. Antes de la apertura: abre la app del Profesor junto al gráfico; lee "
            "régimen, rango y coaching. 2. Formula tu lectura del día en una frase "
            '(aunque sea "hoy no hay nada para mí" — esa también se registra). '
            "3. Cada vez que sientas el impulso de operar: tesis + stop + objetivo "
            "→ Evaluar. El Profesor te devuelve las fricciones ANTES de que cuestes "
            "dinero. 4. Al cierre: --revisar y leer los veredictos. 5. El domingo: "
            "reporte semanal y currículo — tus datos te dicen qué habilidad trabajar "
            "la próxima semana. Si un día no registras nada, el nudge de Telegram te "
            "lo recordará (09:25 ET) — es tu mentor tocándote el hombro.\n\n"
            "TAREA: acumula al menos 3 decisiones registradas. Volumen pequeño, "
            "intención completa."
        ),
        tarea="Acumula 3 decisiones registradas en el diario.",
        verificacion="tres_decisiones",
    ),
    Leccion(
        id="4.2-valida-idea",
        modulo="M4 · Práctica deliberada",
        titulo="Tu primera idea ante el harness",
        cuerpo=(
            'A estas alturas ya notaste algún patrón: "los jueves esto aguanta", '
            '"el retroceso al VWAP a favor funciona", "con rango ancho mejor". '
            "Bien: eso es una HIPÓTESIS, no un edge. La diferencia entre un trader "
            "supersticioso y uno profesional es qué hace a continuación.\n\n"
            "ATLAS tiene el laboratorio listo: expresa tu intuición como filtro "
            "sobre un setup (ruptura de apertura u retroceso a VWAP) y el harness "
            "la examina con 3 compuertas estadísticas sobre 8 años de datos, neta "
            "de costos, con aviso de trampas (probar muchas ideas y quedarte la que "
            "pasa infla los resultados — se llama data snooping y el harness te lo "
            "recuerda). El veredicto es sí/no/insuficiente — y NO te va a gustar "
            'la frecuencia del "no": esa es la señal de que funciona. Al motor '
            "también le rechaza casi todo.\n\n"
            "TAREA: pasa UNA intuición tuya (real, pre-declarada) por --validar y "
            "lee el veredicto completo, incluidos los avisos."
        ),
        tarea="Valida una idea propia con el harness (--validar).",
        verificacion="idea_validada",
    ),
    Leccion(
        id="4.3-compuerta-real",
        modulo="M4 · Práctica deliberada",
        titulo="La compuerta al dinero real (graduación)",
        cuerpo=(
            "La lección más importante del proceso: QUÉ tiene que ser verdad "
            "antes de arriesgar un dólar real — tuyo o de una cuenta fondeada. "
            "(El módulo 5 te enseña el juego específico de las fondeadas.)\n\n"
            "1. Un edge VALIDADO: una forma de operar cuyo sí salió del harness, no "
            "de la sensación de una buena semana. 2. Un proceso demostrado: semanas "
            "de decisiones registradas con fricciones a la baja y R:R estable — tu "
            "reporte y currículo son el expediente. 3. Frenos escritos: riesgo por "
            "operación, pérdida diaria máxima, y qué te saca del mercado (el motor "
            "los tiene en código; tú los tendrás en un documento que firmes contigo). "
            "4. Tamaño de graduación: se empieza con UN micro, aunque el plan diga "
            "que caben más.\n\n"
            "Esto no es prudencia decorativa: es el mismo estándar que este proyecto "
            "se aplica a sí mismo — el motor lleva meses operando bien su proceso en "
            "paper y AUN ASÍ no toca dinero real, porque su edge no pasó el harness. "
            "El día que tú (o él) lo pasen, esta escuela te gradúa. Hasta entonces: "
            "práctica deliberada, en paper, con tu mentor mirando."
        ),
    ),
    # ── Módulo 5 — Camino a la cuenta fondeada ──
    Leccion(
        id="5.1-negocio-prop",
        modulo="M5 · Camino a la cuenta fondeada",
        titulo="Cómo funciona el negocio de las prop firms (y por qué te conviene saberlo)",
        cuerpo=(
            "Una cuenta fondeada no es un regalo: es un negocio. Pagas una cuota "
            "mensual por una EVALUACIÓN (demostrar rentabilidad simulada sin violar "
            "reglas); si la pasas, operas capital de la firma y repartes ganancias "
            "(payout). El detalle incómodo: gran parte del ingreso de las firmas son "
            "las cuotas de los que FALLAN — así que las reglas están diseñadas para "
            "que el impaciente falle. No es una estafa; es un examen con trampas "
            "conocidas, y se pasa conociéndolas.\n\n"
            "Números de referencia (Apex 2026, cuenta 50k): meta de evaluación "
            "+$3,000, trailing drawdown $2,500, hasta 10 contratos. La meta es lo de "
            "MENOS: con MNQ son ~1,500 pts acumulados. Lo que elimina a la mayoría "
            "son el drawdown (lección 5.2) y las reglas de conducta (5.3).\n\n"
            "Mentalidad correcta, desde tu diario hasta el payout: la evaluación no "
            "premia al que más gana — premia al que NO se descalifica. Por eso todo "
            "tu entrenamiento aquí es de proceso: la fondeada es un examen de "
            "disciplina disfrazado de examen de trading."
        ),
    ),
    Leccion(
        id="5.2-trailing-drawdown",
        modulo="M5 · Camino a la cuenta fondeada",
        titulo="El trailing drawdown: la regla que mata",
        cuerpo=(
            "El drawdown de una fondeada NO es como el de tu cuenta: es TRAILING — "
            "un piso que te persigue hacia arriba y nunca baja.\n\n"
            "Ejemplo real (Apex 50k, DD $2,500, versión INTRADÍA sobre PnL "
            "flotante): entras, el trade llega a +$1,500 flotante y no tomas "
            "ganancia; tu piso acaba de subir $1,500 — persigue tu PICO, incluso no "
            "realizado. El precio retrocede a tu entrada y sales sin ganar ni "
            "perder... pero tu equity quedó a $1,500 del piso nuevo. Dos trades "
            "regulares después estás liquidado SIN haber 'perdido' casi nada. Esa "
            "es la trampa número uno.\n\n"
            "Hay dos familias de firmas:\n"
            "· Trailing INTRADÍA (Apex, Topstep): castiga dejar correr ganadores — "
            "  choca de frente con la gestión de dejar respirar un trade.\n"
            "· Trailing EOD (fin de día: MyFundedFutures, Tradeify, Take Profit "
            "  Trader): el piso solo se mueve con cierres diarios — perdona el swing "
            "  intradía.\n\n"
            "Decisión ya tomada en este proyecto (docs/roadmap_apex.md, 2026-06-16): "
            "preferir firma con drawdown EOD antes que mutilar el estilo para "
            "encajar en Apex. Regla práctica que te llevas hoy: con trailing, tomar "
            "parciales no es opcional — cada pico flotante que no cobras se "
            "convierte en piso que te persigue."
        ),
    ),
    Leccion(
        id="5.3-reglas-de-conducta",
        modulo="M5 · Camino a la cuenta fondeada",
        titulo="Las reglas de conducta: consistencia, overnight y pérdida diaria",
        cuerpo=(
            "Tres reglas más que redefinen tu plan (verifica SIEMPRE las de tu "
            "firma exacta antes de pagar):\n\n"
            "1) CONSISTENCIA: ningún día puede ser >~50% del profit total (varía "
            "por firma; en algunas bloquea el payout). Traducción: un home run no "
            "te sirve — te PENALIZA. Este proyecto lo vivió: la operación #76 del "
            "motor ganó +$2,210 en un fin de semana por un hueco de monitoreo; en "
            "una fondeada, ese windfall habría bloqueado el cobro. La consistencia "
            "premia exactamente lo que practica tu diario: muchos días pequeños y "
            "repetibles.\n\n"
            "2) OVERNIGHT: Apex/Topstep exigen todo plano antes de ~4:59 PM ET, "
            "con órdenes canceladas. Algunas firmas EOD lo permiten según plan. "
            "Nota honesta de nuestros datos: la deriva del NQ vive de noche "
            "(verificación NY Fed 2026-07-02) — y en fondeada intradía RENUNCIAS a "
            "ella; tu edge debe ser 100% de proceso intradía.\n\n"
            "3) PÉRDIDA DIARIA (DLL): un mal día no puede llevarse la semana. El "
            "motor de ATLAS la tiene cableada ($1,000 + circuit breaker); tú la "
            "escribirás en tu plan y la respetarás ANTES de que la firma lo haga "
            "por ti.\n\n"
            "Suma de las tres: tamaño pequeño y CONSTANTE, parciales, cero "
            "revancha, plano a la hora. Aburrido a propósito — así se cobra."
        ),
    ),
    Leccion(
        id="5.4-simulacro",
        modulo="M5 · Camino a la cuenta fondeada",
        titulo="Tu simulacro de evaluación (en paper, sin pagar cuota)",
        cuerpo=(
            "Antes de pagar una evaluación real, demuéstrate el proceso donde no "
            "cuesta dinero: tu diario. Esta lección se completa sola cuando tu "
            "diario muestre disciplina de evaluación:\n\n"
            "· 10+ decisiones REVISADAS por el learning loop (volumen suficiente "
            "  para que no sea suerte),\n"
            "· 80%+ con stop declarado (sin stop no hay fondeada que sobrevivas),\n"
            "· ningún día con más de 3 decisiones (el sobreoperar es la primera "
            "  causa de descalificación).\n\n"
            "Cuando la Escuela te la dé por completada, el siguiente paso REAL es: "
            "1) elegir firma con drawdown EOD (comparar MyFundedFutures / Tradeify "
            "/ Take Profit Trader: DD, consistencia, overnight, comisiones, días "
            "mínimos — el plan detallado vive en docs/roadmap_apex.md); 2) escribir "
            "tus frenos (riesgo por trade, DLL propia, hora de plano) y firmarlos "
            "contigo; 3) pagar UNA evaluación y tratarla como lo que es: el mismo "
            "examen que ya pasaste en paper, con las mismas reglas que ya practicas. "
            "Sin edge validado por el harness + este simulacro completo, pagar una "
            "evaluación es donar la cuota — y tu mentor te lo va a recordar."
        ),
        tarea="10+ decisiones revisadas, 80%+ con stop, máx. 3 por día.",
        verificacion="disciplina_fondeada",
    ),
]

_POR_ID = {lec.id: lec for lec in LECCIONES}


# ── Conocimiento vivo: lo que ATLAS aprende fluye a las lecciones ────────────
# El "modo aprendizaje" es el motor corriendo (opera en paper, etiqueta señales,
# descubre patrones, los examina en el harness). Estos anexos leen ese estado en
# el momento de estudiar, así la MISMA lección se amplía sola con el tiempo.


def _trades_cerrados() -> list[dict]:
    """Trades cerrados del motor con su régimen (del contexto guardado por trade)."""
    import json as _json

    out = []
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT pnl, contexto_mercado, fecha_cierre FROM trades "
                "WHERE fecha_cierre IS NOT NULL ORDER BY fecha_cierre"
            ).fetchall()
        for pnl, ctx_json, _fc in rows:
            regimen = None
            try:
                regimen = (_json.loads(ctx_json) or {}).get("regimen")
            except Exception:
                pass
            out.append({"pnl": float(pnl or 0.0), "regimen": regimen or "DESCONOCIDO"})
    except Exception:
        pass
    return out


def _anexo_costo_expectativa() -> str | None:
    # La media cruda de PnL engaña: una sola operación windfall (p.ej. un take no
    # vigilado que corrió un finde) la vuelve positiva aunque el sistema sea
    # break-even. Usa la MISMA auditoría continua que corre tras cada cierre
    # (core.auditoria_edge) — una sola fuente de verdad. Ver la auditoría
    # 2026-07-15 en [[project_op76_dejar_correr_ganadores]].
    from core.auditoria_edge import auditar_edge

    a = auditar_edge()
    if a is None or a["veredicto"] == "SIN_MUESTRA":
        return None
    if a["veredicto"] == "NEGATIVO":
        veredicto_ic = "queda enteramente NEGATIVO → el motor pierde dinero"
    elif a["veredicto"] == "EDGE":
        veredicto_ic = "excluye el cero por arriba → edge positivo"
    else:  # SIN_EDGE
        veredicto_ic = "CRUZA el cero → indistinguible de break-even, sin edge medible"
    cierre = (
        "Sobrevive a ambas pruebas y al peaje: señal rara, a mirar con lupa."
        if a["veredicto"] == "EDGE"
        else "No pasa: media positiva pero SIN edge real — break-even disfrazado "
        "de ganador, justo la trampa de la lección 0.2."
    )
    return (
        f"El motor lleva {a['n']} trades cerrados en paper: win rate {a['wr']:.0%}, "
        f"media {a['media']:+.0f}$/op. Pero la media sola miente; se mide con honestidad:\n"
        f"  · IC95% (bootstrap) de la media: [{a['ci_lo']:+.0f}, {a['ci_hi']:+.0f}]$/op "
        f"— {veredicto_ic}.\n"
        f"  · Quita el MAYOR trade y la media cae a {a['media_sin_mayor']:+.0f}$/op "
        f"(un solo windfall no es un edge).\n"
        f"Un edge de verdad excluye el cero, sobrevive a quitar su mejor trade y "
        f"aún supera el peaje (~$3/RT). {cierre} Se recalcula con cada trade que "
        f"ATLAS cierra."
    )


def _anexo_riesgo() -> str | None:
    ts = _trades_cerrados()
    if len(ts) < 10:
        return None
    peor_racha = racha = 0
    for t in ts:
        racha = racha + 1 if t["pnl"] <= 0 else 0
        peor_racha = max(peor_racha, racha)
    peor = min(t["pnl"] for t in ts)
    return (
        f"Rachas REALES del motor en paper: su peor racha fue {peor_racha} pérdidas "
        f"seguidas y su peor trade {peor:+.0f}$. No es un ejemplo de libro — le pasó "
        f"a este sistema, con reglas y sin emociones. A ti te pasará con ellas: "
        f"dimensiona para sobrevivir a esa racha, no a la racha promedio."
    )


def _anexo_regimen() -> str | None:
    ts = _trades_cerrados()
    if len(ts) < 10:
        return None
    por_reg: dict[str, list[float]] = {}
    for t in ts:
        por_reg.setdefault(t["regimen"], []).append(t["pnl"])
    filas = []
    for reg, pnls in sorted(por_reg.items(), key=lambda kv: -len(kv[1])):
        if len(pnls) < 3 or reg == "DESCONOCIDO":
            continue
        wr = sum(1 for p in pnls if p > 0) / len(pnls)
        filas.append(
            f"  · {reg}: {len(pnls)} trades, WR {wr:.0%}, avg {sum(pnls) / len(pnls):+.0f}$"
        )
    if not filas:
        return None
    return (
        "Resultados REALES del motor por régimen (paper, se actualizan solos):\n"
        + "\n".join(filas)
        + "\nLa lección en datos: el MISMO sistema gana o pierde según el régimen. "
        "Antes de tu tesis, pregunta en cuál estás."
    )


def _anexo_proceso() -> str | None:
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT COUNT(1), SUM(CASE WHEN n_fricciones>0 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN resultado IS NOT NULL THEN 1 ELSE 0 END) "
                "FROM decisiones_profesor WHERE autor='atlas'"
            ).fetchone()
    except Exception:
        return None
    total, con_fric, revisadas = (int(x or 0) for x in row)
    if total < 1:
        return None
    return (
        f"El motor también es alumno: lleva {total} decisiones evaluadas por el "
        f"Profesor ({revisadas} ya revisadas contra el mercado) y le marcó "
        f"fricciones en {con_fric}. Son las MISMAS fricciones que te marcará a ti "
        f"— puedes ver su boletín con: --reporte --autor atlas."
    )


def _anexo_vwap() -> str | None:
    import json as _json

    try:
        data = _json.loads(
            (BASE / "storage" / "backtest_vwap_pullback.json").read_text(encoding="utf-8")
        )
        m = data["variantes"]["Baseline (todos)"]
    except Exception:
        return None
    return (
        f"ATLAS ya estudió este setup con 8 años de datos: {m['n']} retrocesos al "
        f"VWAP, win rate {m['wr']}%, profit factor {m['pf']} neto. Fíjate qué "
        f"delgado es el borde — por eso tus ideas sobre VWAP no se opinan, se "
        f"examinan (lección 4.2)."
    )


def _anexo_ideas() -> str | None:
    import json as _json

    piezas = []
    try:
        data = _json.loads((BASE / "storage" / "minar_ideas.json").read_text(encoding="utf-8"))
        aprobadas = [r for r in data.get("reglas", []) if r.get("votos") == 3]
        piezas.append(
            f"El motor ya presenta este examen cada semana: {data.get('k_reglas', 0)} "
            f"reglas propias examinadas, {len(aprobadas)} pasaron 3/3."
        )
        if aprobadas:
            r = aprobadas[0]
            piezas.append(f"Su mejor hallazgo validado: {r['tipo']} «{r['descripcion']}».")
    except Exception:
        pass
    try:
        archivos = _glob.glob(str(BASE / "storage" / "validar_idea_*.json"))
        veredictos = []
        for a in archivos[:6]:
            d = _json.loads(Path(a).read_text(encoding="utf-8"))
            veredictos.append(f"  · «{d.get('idea', '?')}» → {d.get('veredicto', '?')}")
        if veredictos:
            piezas.append("Ideas ya examinadas por el harness:\n" + "\n".join(veredictos))
    except Exception:
        pass
    return "\n".join(piezas) if piezas else None


ANEXOS = {
    "0.2-el-costo": _anexo_costo_expectativa,
    "0.3-riesgo-de-ruina": _anexo_riesgo,
    "2.2-regimen": _anexo_regimen,
    "2.3-vwap-niveles": _anexo_vwap,
    "3.3-proceso-vs-resultado": _anexo_proceso,
    "4.2-valida-idea": _anexo_ideas,
}


def novedades(dias: int = 7) -> str:
    """Modo enseñar, primera parte: qué aprendió ATLAS mientras no estudiabas.
    Se arma en el momento — cuanto más tiempo aprenda el motor, más trae."""
    L = ["MIENTRAS NO ESTABAS — lo que ATLAS estuvo aprendiendo", ""]

    # Cuánto ha estudiado (contadores vivos)
    try:
        with connect() as conn:
            senales = conn.execute(
                "SELECT COUNT(1) FROM senales_contrafactuales WHERE etiquetado=1"
            ).fetchone()[0]
            trades_n = conn.execute(
                "SELECT COUNT(1) FROM trades WHERE fecha_cierre IS NOT NULL"
            ).fetchone()[0]
        L.append(
            f"Horas de estudio del motor: {senales:,} señales etiquetadas y "
            f"{trades_n} trades cerrados en paper alimentan estas lecciones."
        )
    except Exception:
        pass

    # Lecciones diarias recientes (patrones que el motor anotó)
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT fecha, patron_detectado FROM daily_lessons "
                "WHERE patron_detectado IS NOT NULL AND patron_detectado != '' "
                f"ORDER BY fecha DESC LIMIT {int(dias)}"
            ).fetchall()
        if rows:
            L += ["", "Apuntes recientes de su diario de estudio:"]
            L += [f"  · {f}: {p}" for f, p in rows[:5]]
    except Exception:
        pass

    # Hallazgos validados por el harness
    anexo = _anexo_ideas()
    if anexo:
        L += ["", anexo]

    L += [
        "",
        "Todo esto se inyecta en tus lecciones como «conocimiento vivo»: la misma "
        "lección dirá más el mes que viene que hoy.",
    ]
    return "\n".join(L)


def sesion_estudio() -> str:
    """Modo enseñar completo: novedades + tu lección actual con conocimiento vivo."""
    lec = leccion_actual()
    cuerpo = render_leccion(lec) if lec else "Escuela completa.\n\n" + render_progreso()
    return novedades() + "\n\n" + ("─" * 60) + "\n\n" + cuerpo


# ── Estado (DB) ──────────────────────────────────────────────────────────────


def _asegurar_tabla(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS escuela_progreso ("
        "leccion_id TEXT PRIMARY KEY, ts_utc TEXT NOT NULL)"
    )
    # Multi-usuario (Hito 4): progreso por alumno. usuario_id 0 = dueño.
    cols = [r[1] for r in conn.execute("PRAGMA table_info(escuela_progreso)")]
    if "usuario_id" not in cols:
        # El PK antiguo era leccion_id (un solo alumno). Recreamos con PK
        # compuesto (usuario_id, leccion_id), preservando el progreso previo
        # como del dueño (usuario_id=0).
        conn.execute(
            "CREATE TABLE escuela_progreso_v2 ("
            "usuario_id INTEGER NOT NULL DEFAULT 0, leccion_id TEXT NOT NULL, "
            "ts_utc TEXT NOT NULL, PRIMARY KEY (usuario_id, leccion_id))"
        )
        conn.execute(
            "INSERT OR IGNORE INTO escuela_progreso_v2 (usuario_id, leccion_id, ts_utc) "
            "SELECT 0, leccion_id, ts_utc FROM escuela_progreso"
        )
        conn.execute("DROP TABLE escuela_progreso")
        conn.execute("ALTER TABLE escuela_progreso_v2 RENAME TO escuela_progreso")
        conn.commit()
    # Garantizar usuario_id en la tabla compartida de decisiones (el motor la
    # crea sin esa columna en instalaciones viejas).
    try:
        conn.execute("ALTER TABLE decisiones_profesor ADD COLUMN usuario_id INTEGER DEFAULT 0")
    except Exception:
        pass  # ya existe o la tabla aún no se creó


def completadas(usuario_id: int = 0) -> set[str]:
    try:
        with connect() as conn:
            _asegurar_tabla(conn)
            return {
                r[0]
                for r in conn.execute(
                    "SELECT leccion_id FROM escuela_progreso WHERE usuario_id=?", (usuario_id,)
                )
            }
    except Exception:
        return set()


def leccion_actual(usuario_id: int = 0) -> Leccion | None:
    """La primera lección no completada (None = escuela terminada)."""
    hechas = completadas(usuario_id)
    for lec in LECCIONES:
        if lec.id not in hechas:
            return lec
    return None


def completar(leccion_id: str | None = None, usuario_id: int = 0) -> tuple[bool, str]:
    """Intenta completar una lección (por defecto, la actual). Las lecciones con
    tarea exigen que su verificación pase contra los datos reales del alumno."""
    lec = _POR_ID.get(leccion_id) if leccion_id else leccion_actual(usuario_id)
    if lec is None:
        return False, "La escuela está completa — ya estás en práctica deliberada."
    if lec.id in completadas(usuario_id):
        return False, f"La lección {lec.id} ya estaba completada."

    if lec.verificacion:
        ok, msg = VERIFICACIONES[lec.verificacion](usuario_id)
        if not ok:
            return False, f"Tarea pendiente — {msg}"
        detalle = msg
    else:
        detalle = "Lección teórica completada."

    with connect() as conn:
        _asegurar_tabla(conn)
        conn.execute(
            "INSERT OR IGNORE INTO escuela_progreso (usuario_id, leccion_id, ts_utc) "
            "VALUES (?, ?, ?)",
            (usuario_id, lec.id, datetime.now(UTC).isoformat()),
        )
        conn.commit()
    if usuario_id == 0:
        _espejar_vault()  # el vault de Obsidian es del dueño
    siguiente = leccion_actual(usuario_id)
    prox = (
        f"\nSiguiente: {siguiente.id} — {siguiente.titulo}"
        if siguiente
        else (
            "\n¡Escuela completa! Tu mentor sigue contigo: coaching en vivo, "
            "reporte semanal y currículo."
        )
    )
    return True, f"✓ {lec.id} completada. {detalle}{prox}"


# ── Render ───────────────────────────────────────────────────────────────────


def render_leccion(lec: Leccion, usuario_id: int = 0) -> str:
    hechas = completadas(usuario_id)
    pos = LECCIONES.index(lec) + 1
    L = [
        f"ESCUELA DEL PROFESOR — lección {pos}/{len(LECCIONES)} ({len(hechas)} completadas)",
        "",
        f"{lec.modulo}",
        f"═ {lec.titulo} ═",
        "",
        lec.cuerpo,
    ]
    anexo_fn = ANEXOS.get(lec.id)
    if anexo_fn is not None:
        try:
            anexo = anexo_fn()
        except Exception:
            anexo = None
        if anexo:
            L += [
                "",
                "CONOCIMIENTO VIVO (lo que ATLAS ha aprendido — se actualiza solo):",
                anexo,
            ]
    if lec.tarea:
        L += ["", f"TAREA (verificada con tus datos): {lec.tarea}"]
        L += ["   Cuando la hagas, pide completar la lección y la Escuela lo comprueba."]
    else:
        L += ["", "(Lección teórica: pide completarla cuando la hayas leído.)"]
    return "\n".join(L)


def render_progreso(usuario_id: int = 0) -> str:
    hechas = completadas(usuario_id)
    actual = leccion_actual(usuario_id)
    L = [f"ESCUELA DEL PROFESOR — progreso {len(hechas)}/{len(LECCIONES)}", ""]
    modulo_prev = None
    for lec in LECCIONES:
        if lec.modulo != modulo_prev:
            L.append(f"{lec.modulo}")
            modulo_prev = lec.modulo
        marca = "✓" if lec.id in hechas else ("" if lec is actual else "· ")
        tarea = " " if lec.tarea else ""
        L.append(f"  {marca} {lec.id} — {lec.titulo}{tarea}")
    L.append("")
    if actual is None:
        L.append("Escuela completa.")
    else:
        L.append(f"Ahora: {actual.id} — {actual.titulo}")
    return "\n".join(L)


def _espejar_vault() -> None:
    try:
        if not VAULT_ESCUELA.parent.exists():
            return
        actual = leccion_actual()
        cuerpo = render_progreso()
        if actual is not None:
            cuerpo += "\n\n---\n\n" + render_leccion(actual)
        VAULT_ESCUELA.write_text(
            "# Escuela del Profesor\n\n"
            "> Mentoría desde cero. Ver también [[curriculo]] (habilidades en "
            "práctica) y [[reportes-semanales]].\n\n"
            "```\n" + cuerpo + "\n```\n",
            encoding="utf-8",
        )
    except Exception:
        pass


def main():
    import argparse

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Escuela del Profesor — mentoría desde cero.")
    ap.add_argument(
        "accion",
        nargs="?",
        default="sesion",
        choices=["sesion", "leccion", "completar", "progreso"],
        help="sesion = modo enseñar (novedades + lección) | leccion = solo la actual | "
        "completar = intentar completarla | progreso = mapa",
    )
    args = ap.parse_args()

    if args.accion == "progreso":
        print(render_progreso())
    elif args.accion == "completar":
        _ok, msg = completar()
        print(msg)
    elif args.accion == "leccion":
        lec = leccion_actual()
        print(render_leccion(lec) if lec else "Escuela completa.\n\n" + render_progreso())
    else:
        print(sesion_estudio())
    _espejar_vault()


if __name__ == "__main__":
    main()
