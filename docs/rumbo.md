# Rumbo del proyecto ATLAS

> Documento canónico de dirección. Si otro doc contradice a este, **manda este**.
> Decidido 2026-06-27; **fusionado 2026-07-02** (decisión del usuario: unir la fase
> original —bot autónomo→cuenta fondeada— con la fase Profesor+harness).
> Revisar cuando cambien la motivación o las compuertas.

## Norte (una frase)

**ATLAS entrena a DOS traders a la vez — al usuario humano y a sí mismo — con un
mismo profesor y un mismo harness de validación; el primero de los dos que produzca
un edge validado asciende hacia la cuenta fondeada.**

- **Carril humano:** el usuario aprende a operar NQ (trader discrecional con
  criterio). El Profesor coachea contexto y proceso, NUNCA predice.
- **Carril máquina:** el motor autónomo opera en **IB paper** (sin dinero real),
  registra sus decisiones como alumno del mismo Profesor, y sus patrones
  descubiertos se validan con el mismo harness que las intuiciones del humano.
- **Compuerta compartida:** nada asciende a dinero real / cuenta fondeada sin pasar
  las 3 compuertas del harness. Ni la corazonada del humano ni la estadística del bot.

## Por qué este rumbo (lo que ya probamos)

1. **El alpha direccional no existe en OHLCV crudo** (investigación 2026-06-17, 6
   backtests rigurosos en NQ + cripto). El "edge" aparente era siempre la deriva
   alcista. Market-neutral dio un solo sí-parcial demasiado fino para arriesgar.
   → Un auto-trader direccional para ingresos **no tiene base honesta**.
2. **El activo real** que quedó de esa investigación es el **harness honesto** (IC,
   deciles neto, Deflated Sharpe, permutación, block-bootstrap, control de azar,
   costos) + la infraestructura autónoma (agentes, IB, Obsidian, learning loop).
3. La única vía honesta a un edge es **que el humano lo desarrolle** con criterio, y
   que el harness lo valide antes de creérselo. De ahí Profesor (formar criterio) +
   harness (validar criterio).

## Los carriles (y su prioridad) — fusión 2026-07-02

| Carril | Rol | Prioridad |
|--------|-----|-----------|
| **Profesor en tiempo real** | Cara de uso diario del carril humano: enseña contexto y razonamiento, **NUNCA predice**. App de escritorio junto a TradingView + learning loop que juzga el PROCESO (del humano Y del motor — "ATLAS como alumno"). | **Primario** |
| **Harness honesto** | Columna de validación compartida: convierte una intuición (humana o descubierta por el motor) en un "sí/no" con rigor antes de confiar en ella. `valida_idea` con setups ORB y VWAP. | **Soporte (primario)** |
| **Motor autónomo en IB paper** | Carril máquina: opera en paper (broker `ib_paper`), alimenta al Profesor con contexto vivo, genera decisiones-alumno y materia prima para la investigación (contrafactuales, patrones, post-mortems). **Cero dinero real.** | **Activo** |
| **Investigación de edge propio** | Market-neutral / pairs / filtros sobre setups (ORB, VWAP) / datos alternativos; asciende solo si cruza TODAS las compuertas del harness. | **Activo (fondo)** |
| **Cuenta fondeada (Apex/Tradeify/MFFU)** | Objetivo de diseño **gateado**: se persigue en cuanto un edge (del humano o del motor) pase el harness. Doc: `roadmap_apex.md`. | **Compuerta** |

**Principios rectores no negociables:**
1. El Profesor enseña contexto y razonamiento al humano, **nunca predice dirección**
   — probamos que decir "compra" sería mentir con falsa confianza.
2. El motor **no toca dinero real ni cuenta fondeada** sin un edge validado por el
   harness — probamos (2026-06-17) que sus señales direccionales OHLCV no lo tienen.
3. Un solo estándar de evidencia para los dos alumnos: las 3 compuertas, netas de
   costos, con aviso de data-snooping.

## Qué es el motor tras la fusión

El motor (`background_engine`, modo `aprendizaje`, broker `ib_paper`) es el **alumno
autónomo** y el generador de materia prima del carril de investigación:

- Opera en IB paper con su stack completo (régimen, sizing, trailing, circuit
  breaker, learning loop, contrafactuales ~400/día, descubridor de patrones).
- Cada trade suyo se registra como decisión `autor=atlas` y el Profesor lo evalúa
  con las MISMAS fricciones que al humano (espejos `reportes-atlas.md`/
  `curriculo-atlas.md`) — ejemplo diario trabajado para el humano, y medición
  honesta de si el proceso del motor mejora.
- Sus hallazgos (patrones, filtros con buena pinta) NO se creen por PnL de paper:
  se formalizan como `IdeaSpec` y pasan por `validar_idea` igual que una corazonada
  humana.

## Roadmap por fases (con compuertas)

### Fase A — Loop de práctica diaria sin fricción *(EN CURSO)*
El hábito que de verdad te hace mejor: mirar NQ → tesis → Profesor coachea contexto →
registras la decisión (tesis/invalidación/objetivo/R:R) → el learning loop juzga tu
**proceso** (no el resultado). Casi todo existe (`profesor_tiempo_real`,
`diario-decisiones`, `revisar_decisiones`, app flotante).
- [x] **Reporte semanal de práctica deliberada** (2026-06-27): `reporte_semanal()` agrega
      TUS decisiones, las clasifica por cuadrante PROCESO×RESULTADO, saca fricciones
      recurrentes (contra-tendencia, ruptura en rango, sin stop, R:R bajo, sobreoperar) y
      un **foco de la semana**. CLI `--reporte [--dias N] [--telegram]`, push automático
      cada ~7 días en `correr_loop`, espejo en `C:\ATLAS-Knowledge\Profesor\
      reportes-semanales.md`. Tests pasan. Ver `docs/handoff_fase_a.md`.
- [ ] Confirmar que la app de escritorio + el learning loop corren fiables a diario (usar
      el Profesor de verdad y registrar tesis para que el reporte tenga datos).
- [x] Botón "📈 Reporte semanal" en la app de escritorio (`ui/profesor_app.py`, 2026-06-27):
      `on_reporte` en hilo llama `reporte_semanal()` y lo muestra (con Telegram opcional).
- **Compuerta:** 2 semanas de uso diario con decisiones registradas y revisadas.

### Fase B — Currículo / aprendizaje estructurado *(EN CURSO)*
- [x] **Currículo de habilidades** (2026-06-27): `core/curriculo.py` define 6 habilidades
      núcleo (tesis clara, gestión de riesgo+R:R, lectura del régimen, alineación de
      tendencias, disciplina de stop, anti-sobreoperar). Para cada decisión **infiere
      automáticamente** qué habilidades ejercitó y si las demostró bien (sin etiquetado
      manual, desde los datos ya capturados). `reporte_curriculo()` mide el **progreso por
      habilidad** (no por PnL) y señala la habilidad a trabajar. CLI `--curriculo`, botón en
      la app, espejo en `Profesor/curriculo.md`. Tests 8/8. Ver `docs/handoff_fase_a.md`.
- [ ] Usarlo con decisiones reales para que el progreso por habilidad tenga señal.
- [x] (2026-07-02) Habilidades "anclaje en niveles (VWAP/estructura)" y "estructura de
      sesión" ahora SÍ se puntúan, con datos ya capturados: la tesis (¿nombra su nivel de
      referencia?) y la hora ET de la decisión (¿RTH fuera del lunch?). Además el coaching
      en vivo añade las fricciones correspondientes y el reporte semanal las agrega como
      buckets. Currículo: 8 habilidades.
- [x] (2026-07-02) **Escuela del Profesor** (`core/escuela.py`): mentoría estructurada
      DESDE CERO — 20 lecciones en 6 módulos (terreno de juego, mecánica, lectura del
      mercado, proceso, práctica deliberada, y **camino a la cuenta fondeada**: negocio
      prop, trailing drawdown, consistencia/overnight/DLL, simulacro de evaluación con
      verificación en el diario) escritas con la evidencia real del proyecto
      (costos medidos, PF 1.02 del backtest de 8 años, fricciones del learning loop,
      compuertas del harness). Progresión gateada: las lecciones de práctica se completan
      con TAREAS VERIFICADAS contra los datos del alumno (primera decisión registrada,
      decisión con stop+objetivo, decisión revisada, 3 decisiones, idea validada) — no
      con "marcar como leído". CLI `--escuela/--escuela-completar/--escuela-progreso`,
      botones en la app, espejo `Profesor/escuela.md`, progreso en DB. La graduación
      final enseña la compuerta al dinero real (el mismo estándar del rumbo).
- [x] (2026-07-02) **Modo enseñar con conocimiento vivo**: las lecciones se amplían
      SOLAS con lo que el motor aprende — anexos dinámicos que leen el estado actual al
      estudiar (expectativa y rachas reales del motor, resultados por régimen, pool VWAP,
      fricciones del motor-alumno, ideas/reglas validadas por el harness) + resumen
      "mientras no estabas" (contadores de estudio, apuntes del diario del motor,
      hallazgos del minero). `--ensenar` en el Profesor, `python -m core.escuela sesion`,
      botón "🏫 Modo enseñar" en la app. El modo aprendizaje es el motor corriendo:
      cuanto más tiempo opere, más completa es la misma lección.
- [x] (2026-07-02) **ATLAS como alumno**: los trades autónomos del motor se registran como
      decisiones con `autor='atlas'` (hook en la apertura con el plan original + barrido de
      respaldo) y el profesor los evalúa con las MISMAS fricciones que a un humano; el
      learning loop los revisa igual. Métricas humanas (reporte/currículo/nudge) filtran
      `autor='humano'` — nunca se mezclan. Ver con `--reporte/--curriculo --autor atlas`
      (espejos separados `reportes-atlas.md`/`curriculo-atlas.md`). Sirve de ejemplo diario
      trabajado: ver al profesor corregir al motor enseña el marco sin arriesgar nada.
- **Compuerta:** currículo cubierto + mejora medible en las fricciones de la Fase A.

### Fase C — Puente al harness *(EN CURSO)*
- [x] **Comando "valida mi idea"** (2026-06-29): `training/validar_idea.py` toma un setup
      repetible expresado como FILTRO sobre los candidatos del ORB (lado / días / a favor
      o en contra de la dirección interna / rango) y lo pasa por las **3 compuertas
      honestas** del harness, netas de costos: bootstrap IC95% de la media, permutación
      vs subconjuntos aleatorios del mismo tamaño, y walk-forward train(≤2023)/test(≥2024).
      Más una compuerta de **poder** (n mínimo → si no, INSUFICIENTE). Veredicto sí/no
      limpio (votos/3) + aviso de data-snooping. CLI `python -m training.validar_idea` o
      `python -m core.profesor_tiempo_real --validar "nombre" --vdias jue ...`. Espejo en
      `Profesor/valida-idea-*.md` + `storage/validar_idea_*.json`. Tests 10/10. Probado en
      vivo: la idea "ruptura solo jueves" (PF 1.26 vs 1.05 base) saca **NO — probable azar**
      (1/3: IC incluye 0, p=0.061), coherente con la validación ORB previa.
- [x] (2026-07-02) **Segundo setup: retroceso a VWAP** (`training/backtest_vwap_pullback.py`):
      el "límite honesto" era que solo se validaban ideas expresables como filtro del ORB.
      Ahora `--setup vwap` (Profesor: `--vsetup vwap`) valida ideas ancladas en el VWAP —
      justo la habilidad "anclaje en niveles" del currículo. Reglas pre-declaradas sin
      optimizar (extensión ≥30 pts desde 10:00 ET fija el lado, entrada al primer toque
      del VWAP 10:30-15:00, stop fijo 30 pts, salida 15:55; MNQ, neto de costos). Pool:
      1,803 candidatos 2019-2026, PF base 1.12. Mismas 3 compuertas + poder. Ejemplo
      honesto verificado: "solo largos" da 2/3 (PROMETEDOR) pero la permutación (p=0.056)
      sospecha deriva alcista, coherente con la investigación 2026-06-17.
- [x] (2026-07-02) **Botón "🔬 Valida mi idea" en la app** (`ui/profesor_app.py`):
      formulario completo (setup orb/vwap/momentum, lado, días, alineación, magnitud,
      vol. relativo, cruces VWAP) → examina en hilo y muestra el veredicto. Ya no hace
      falta CLI para pasar una intuición por el harness.
- [x] (2026-07-02) **Cola de material de estudio examinada 7/7** (ver
      `RAW/articulos/material-de-estudio-2026-07.md` en el vault): 6 NO honestos +
      1 PARCIAL (overnight drift verificado en datos propios). Dejó 3 setups
      permanentes, 3 dimensiones de filtro, protocolo de selección de pares y HMM
      causal como infraestructura.
- [ ] Usarlo con una intuición REAL tuya (no de prueba) y registrar el sí/no en el vault.
- **Compuerta:** al menos una intuición tuya pasada por el harness (sí o no limpio).

### Fase D — Carril máquina + investigación de edge *(ACTIVO tras la fusión 2026-07-02)*
- [x] (2026-07-02) **Motor reactivado en IB paper** (`broker.tipo: ib_paper`): el bot
      vuelve a operar contra el Gateway (cuenta paper DU1234567, $0 reales) con todo su
      stack de aprendizaje. Además cierra la verificación en vivo pendiente del fix de
      reconexión IB (rotación de clientId, `docs/handoff_feed_ib.md`).
- [x] (2026-07-02) ATLAS como alumno del Profesor (hecho en Fase B — es el puente).
- [x] (2026-07-02) **Minar los hallazgos del motor hacia el harness**
      (`training/minar_ideas.py` + job semanal `minar_ideas` dom 14:30 UTC): las reglas
      del descubridor de patrones presentan examen ante las 3 compuertas sobre el 20%
      fuera-de-muestra que el árbol nunca vio, con corrección Bonferroni por barrido y
      neto de costos; anti-reglas se validan en espejo (evitar señales perdedoras).
      Espejo en `Patrones/patrones-harness.md`. Primer examen real: 5 reglas, 1 pasa
      3/3 (anti-regla que confirma con p=0.0002 que el endurecimiento de umbral bloquea
      señales que pierden ~41 pts netos a 30 min). Límite honesto declarado: outcome =
      ret_30m, no un trade completo — lo que pase necesita backtest como setup antes de
      operarse.
- [x] (2026-07-02) **Pairs ETF con protocolo de selección** (`training/pairs_etf_faseD.py`,
      pre-declarado completo): la selección en train funcionó (eligió EWA-EWC y KO-PEP,
      rechazó el control QQQ-SPY) pero el test 2022-2026 dio **NO confirmado** (KO-PEP
      se rompió; EWA-EWC prometedor sin poder, PF 1.27 con N=34). Re-examen pre-declarado
      ~2027-07; universo y regla CONGELADOS. Ver `camino-d-pairs-etf-2026-07.md`.
- [ ] Datos alternativos / pairs intradía (NQ-ES requiere comprar datos ES): en pausa;
      solo promover si cruza TODAS las compuertas.

### GATEADO — Cuenta fondeada (antes "dormido")
Ya no está congelado como objetivo: **se persigue activamente en cuanto un edge
(humano o del motor) pase el harness**. Hasta entonces, nada de dinero real ni
evaluaciones pagadas. `roadmap_apex.md` es el plan de ejecución para ese momento.

## Higiene para quitar la incoherencia *(hecho 2026-06-27)*
- [x] README reescrito: "rumbo = entrenar al humano", auto-trading dormido.
- [x] Este `docs/rumbo.md` como fuente de verdad.
- [x] `roadmap_apex.md`: cabecera "⏸️ DORMIDO — ver rumbo.md" (ya presente, verificado 2026-07-02).
