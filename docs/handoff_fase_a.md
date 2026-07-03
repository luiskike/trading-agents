# Handoff — Fase A (loop de práctica diaria) · 2026-06-27

> **Cómo continuar:** lee este doc + [`docs/rumbo.md`](rumbo.md). El rumbo manda.
> Estado: **Fase A en curso.** El deliverable principal (reporte semanal de práctica
> deliberada) está **hecho, testeado y commiteado**. Falta sobre todo **usar el
> Profesor a diario** para que el reporte tenga datos reales, y un botón opcional en la app.

## Contexto en 30 segundos

El proyecto cambió de rumbo (ver `docs/rumbo.md`): ATLAS = **sistema de entrenamiento
honesto para volver buen trader de NQ al usuario**. Cara visible = **Profesor en tiempo
real** (`core/profesor_tiempo_real.py`) que enseña contexto y **nunca predice**. Columna
de validación = el **harness honesto** (carpeta `training/`). Auto-trading/Apex **dormido**
(no hay edge direccional probado). El motor en simulado solo da contexto vivo al Profesor.

## Qué se construyó hoy (Fase A)

**Reporte semanal de práctica deliberada** en `core/profesor_tiempo_real.py`:

- `reporte_semanal(dias=7, html=False)` — lee las decisiones del alumno de la ventana
  (tabla `decisiones_profesor`), las agrega y devuelve el reporte. Espeja una copia humana
  en `C:\ATLAS-Knowledge\Profesor\reportes-semanales.md`.
- Lógica pura (testeable sin DB): `_clasificar_decision`, `_agregar_decisiones`,
  `_focos_semana`, `_render_reporte`. Clasifica cada decisión revisada por cuadrante
  PROCESO×RESULTADO (sólido ✅ / suerte ⚠️ / pérdida de buen proceso 🟦 / fricción
  materializada 🟥) y saca:
  - % contra-tendencia, decisiones sin stop, R:R planeado promedio, MFE/MAE medio,
    fricciones recurrentes (buckets: contra-tendencia, ruptura en rango, sobreextendido,
    consenso en contra, tesis vaga, sobreoperar), días de sobreoperar.
  - **Foco de la semana**: 1–3 mejoras concretas derivadas SOLO de los datos (honesto).
- **CLI:** `python -m core.profesor_tiempo_real --reporte [--dias N] [--telegram]`.
- **Push automático** cada ~7 días dentro de `correr_loop` (`_quizas_push_reporte`,
  marcador persistente `C:\ATLAS-Knowledge\Profesor\.ultimo_reporte`).
- **Robustez consola:** `main()` reconfigura stdout a UTF-8 (los emojis rompían cp1252).
- **Tests:** `tests/test_profesor.py` (+6 casos de agregación, 9/9 verdes). Ruff limpio.

Construido **encima** del learning loop ya existente (no se duplicó): `evaluar_propuesta`
(registra la decisión + fricciones), `revisar_decisiones`/`_revisar_una` (la juzga contra
el mercado real y rellena resultado/MFE/MAE/veredicto).

## Cómo se usa (flujo del alumno)

1. Arranca el Profesor (elige uno):
   - App de escritorio flotante junto a TradingView: `start_profesor_app.bat`
     (`python -m ui.profesor_app`).
   - Push a Telegram + learning loop + reporte automático: `start_profesor.bat`
     (`python -m core.profesor_tiempo_real --loop --intervalo 15`).
2. Antes de operar, mira el coaching de contexto (app o `--telegram` sin args).
3. Registra tu tesis (esto alimenta el reporte):
   `python -m core.profesor_tiempo_real --evaluar BUY "rompe el rango con volumen" --stop 29350 --target 29500`
4. Más tarde, el loop revisa la decisión y manda la lección. Manual:
   `python -m core.profesor_tiempo_real --revisar`
5. Semanal (o automático): `python -m core.profesor_tiempo_real --reporte --dias 7 --telegram`

> Hoy el reporte sale "0 decisiones" porque aún no has registrado tesis. En cuanto uses
> `--evaluar` unos días, el reporte empieza a enseñarte tus patrones.

## Próximos pasos (en orden) para la siguiente sesión

1. **(Datos)** Usar el Profesor a diario y registrar decisiones reales — sin esto el
   reporte no tiene de qué aprender. Es la compuerta de la Fase A (2 semanas de uso).
2. ~~Botón "📈 Reporte semanal" en `ui/profesor_app.py`~~ ✅ HECHO (2026-06-27): `on_reporte`
   en hilo llama `reporte_semanal()` y lo muestra (Telegram opcional). **Verificado en GUI
   real (2026-07-02):** la app arranca sin errores, refresca precio/coaching en vivo, y los
   clics en "Reporte semanal" y "Currículo" generan sus espejos en el vault (entradas
   15:49 y 15:43 UTC). El "Modo manual" también corrió (captura PNG guardada).
3. ~~(Fase B) Currículo de habilidades~~ ✅ HECHO (2026-06-27): `core/curriculo.py` +
   `reporte_curriculo()` + CLI `--curriculo` + botón en la app. Infiere por decisión qué
   habilidades ejercitó y mide el progreso por habilidad (no PnL). Falta probar el botón en
   GUI y usarlo con decisiones reales. Probado end-to-end con datos sintéticos (foco salió
   "Lectura del régimen" 33%).
4. ~~(Fase C) Puente al harness~~ ✅ HECHO (2026-06-29): `training/validar_idea.py` +
   `--validar` en el Profesor. Toma un setup repetible como FILTRO sobre los candidatos
   del ORB y lo pasa por 3 compuertas honestas (bootstrap IC, permutación, walk-forward)
   + compuerta de poder → veredicto sí/no limpio. Tests 10/10. Probado en vivo (la idea
   "jueves" sale NO/probable azar, 1/3). Ver `docs/handoff_fase_c.md`. **Falta: usarlo con
   una intuición REAL tuya.**

## Fase C — Valida mi idea (resumen)

- `training/validar_idea.py` (lógica pura + CLI): `IdeaSpec` (filtro: lado/días/alineado/
  rango), `aplicar_filtro`, `gate_bootstrap`, `gate_permutacion`, `gate_walkforward`,
  `validar` → `Resultado` (votos/3, veredicto, avisos), `render`, `guardar`.
- Reutiliza la infra ORB probada (`backtest_orb_filtros.simular_todos` + `metricas` +
  `COSTO_RT`), cacheada para no re-simular 8 años entre ideas. Sin deps nuevas.
- Honestidad incorporada: compuerta de poder (n<30 → INSUFICIENTE), todo NETO de costos,
  aviso de data-snooping, y nota si el PF filtrado no supera al ORB base.
- Uso: `python -m core.profesor_tiempo_real --validar "ruptura jueves" --vdias jue
  [--vlado BUY] [--valineado|--vcontra] [--vrango-min 60]`; o módulo directo
  `python -m training.validar_idea "..." --dias jue`. Tests: `tests/test_validar_idea.py`.
- **Límite honesto:** ~~hoy solo valida ideas expresables como filtro del ORB~~ →
  (2026-07-02) hay un **segundo setup**: retroceso a VWAP (`--setup vwap` en el módulo,
  `--vsetup vwap` en el Profesor; `training/backtest_vwap_pullback.py`, reglas
  pre-declaradas sin optimizar, pool 1,803 candidatos 2019-2026, PF base 1.12, tests
  9/9 en `tests/test_vwap_pullback.py`). Ideas fuera de ORB/VWAP siguen necesitando
  su generador.

## Fase B — Currículo (resumen)

- `core/curriculo.py` (lógica pura): `HABILIDADES` (6 competencias), `evaluar_habilidades`
  (por decisión → True/False/None por habilidad), `progreso_curriculo`, `siguiente_foco`,
  `render_curriculo`. Tests: `tests/test_curriculo.py` (8/8).
- `ProfesorTiempoReal.reporte_curriculo(dias=30, html)` lee las decisiones y rinde el
  progreso; espejo en `C:\ATLAS-Knowledge\Profesor\curriculo.md`.
- Verás: por cada habilidad estado (dominado ✅ / en progreso 🟡 / a trabajar 🔸 / sin datos
  ⚪) + X/Y bien + la **habilidad a trabajar ahora**.
- Uso: `python -m core.profesor_tiempo_real --curriculo` o el botón "🎓 Currículo" en la app.

## Archivos tocados hoy
- `core/profesor_tiempo_real.py` — reporte semanal + push automático + stdout UTF-8.
- `tests/test_profesor.py` — tests de agregación.
- `docs/rumbo.md` — Fase A marcada en curso, reporte hecho.
- `docs/handoff_fase_a.md` — este doc.

## Verificación
- `venv/Scripts/python.exe -m pytest tests/test_profesor.py -q` → 9 passed.
- `venv/Scripts/python.exe -m ruff check core/profesor_tiempo_real.py tests/test_profesor.py` → limpio.
- `venv/Scripts/python.exe -m core.profesor_tiempo_real --reporte --dias 30` → imprime y espeja al vault.

## Actualización 2026-07-02 (sesión autónoma)

- **Currículo pasa de 6 a 8 habilidades**: "Anclaje en niveles (VWAP/estructura)"
  (¿la tesis nombra su nivel de referencia? — `NIVEL_KEYWORDS`) y "Estructura de
  sesión" (¿la decisión cae en RTH fuera del lunch, por hora ET del `ts_utc`?).
  El coaching en vivo añade las fricciones equivalentes y el reporte semanal las
  agrega como buckets. Tests: `test_curriculo.py` 10/10.
- **Nudge de práctica** (`core/nudge_practica.py`): lun–vie 09:25 ET, si no hay
  decisiones hoy, Telegram recuerda con la racha real. Gate:
  `profesor.nudge_practica` en config. Tests 5/5.
- **Catch-up de jobs diarios** en `background_engine`: si el motor no estaba vivo
  a la hora del cron, `lesson_diaria` y `sentiment_diario` se recuperan al
  arranque (validado en vivo, y validado que NO doble-dispara si la fila ya existe).
- **`config.yaml` ya no se reescribe por trade**: `trailing_stop.resultados` migró
  a `storage/trailing_resultados.json` (era lo que borraba los comentarios).
- Revisión sentiment↔pnl (pendiente del 2026-07-01): **INSUFICIENTE** (5 lecturas
  en 20 días por los huecos de uptime que motivaron el catch-up). Reprogramada ~2026-08-01.
- Suite completa: **72/72**.

## Actualización 2026-07-02 (tarde) — segundo setup del harness

- **"Valida mi idea" ya no es solo ORB**: nuevo generador de candidatos
  `training/backtest_vwap_pullback.py` (retroceso al VWAP de sesión — la habilidad
  "anclaje en niveles" del currículo). `validar_idea` ganó `--setup orb|vwap`
  (registro `SETUPS`, cache por setup, magnitud genérica `magnitud`/`orb_range`)
  y el Profesor `--vsetup`. Ej.:
  `python -m core.profesor_tiempo_real --validar "toque vwap solo largos" --vsetup vwap --vlado BUY`
- Reglas del setup pre-declaradas (NO optimizadas): extensión ≥30 pts desde 10:00 ET
  fija el lado; entrada al primer toque del VWAP 10:30–15:00; stop fijo 30 pts;
  salida 15:55 ET; MNQ $2/pt, neto de costos. Pool: 1,803 candidatos 2019–2026,
  PF base 1.12 (baseline en `storage/backtest_vwap_pullback.json`).
- Verificación honesta end-to-end: "solo largos" → 2/3 PROMETEDOR, pero permutación
  p=0.056 (la mejora se parece a la deriva alcista, no a un edge del filtro).
- Sistema en vivo verificado tras el reinicio de hoy: reconciliación cerró el trade
  #108 al stop teórico, decisión 117 (autor=atlas) registrada y revisada por el
  learning loop.
- Suite completa: **87/87**. Ruff limpio.

## Actualización 2026-07-02 (noche) — FUSIÓN de las dos fases del proyecto

Decisión del usuario: fusionar el proyecto original (bot autónomo → cuenta fondeada)
con la fase Profesor+harness. **Nuevo norte en `docs/rumbo.md`: un profesor, un
harness, dos alumnos.**

- `config.yaml` → `broker.tipo: ib_paper`: el motor volvió a operar contra IB
  Gateway paper (DU1234567, $0 reales). Verificado en vivo tras reinicio 15:28:
  conectado al primer intento (clientId 475), suscripción persistente MNQ (contrato
  sep-2026 — rollover OK), precio inicial 29,553.50. Esto también cierra la
  verificación pendiente de `docs/handoff_feed_ib.md` (la reconexión con rotación
  de clientId quedará ejercitada con el uso). Datos IB diferidos (warning 10167),
  como siempre en esta cuenta paper.
- `docs/rumbo.md` reescrito (norte, carriles, Fase D activa, cuenta fondeada pasa
  de DORMIDA a GATEADA), README y cabecera de `roadmap_apex.md` alineados.
- Compuerta intacta: nada de dinero real/evaluaciones hasta que un edge (humano o
  del motor) pase las 3 compuertas del harness.
- Siguiente paso del carril máquina: minar patrones del descubridor/contrafactuales
  → `IdeaSpec` → `validar_idea` (mismo estándar que las corazonadas humanas).
  **HECHO la misma noche** — ver abajo.

## Actualización 2026-07-02 (noche, 2) — el carril máquina presenta exámenes

- **`training/minar_ideas.py`**: puente descubridor → harness. Toma las reglas
  candidatas del árbol (`tools/descubridor_patrones.py`, refactor: la lógica pura
  ahora es `entrenar_y_extraer(df)`) y las pasa por bootstrap + permutación +
  walk-forward **solo sobre el 20% temporal fuera-de-muestra**, neto de costos,
  con **Bonferroni** (k reglas → p<0.05/k). Anti-reglas en espejo. Compuerta de
  poder n≥30 OOS. CLI `python -m training.minar_ideas`; job semanal
  `minar_ideas_semanal` (dom 14:30 UTC, tras el meta tracker) en background_engine
  — activo tras el próximo reinicio del motor.
- Salidas: `storage/minar_ideas.json` + vault `Patrones/patrones-harness.md`.
- **Primer examen real** (4,285 señales, 857 OOS): 5 reglas → 1 SÍ 3/3: anti-regla
  "volumen_relativo≤2.13 y umbral>0.47 y f2∈(0.06,0.14]" pierde 41 pts netos
  (IC95 [+29,+53] en espejo, p=0.0002 < 0.01 corregido, ambas mitades OOS
  positivas) — valida que el endurecimiento de umbral bloquea señales perdedoras.
  El resto: INSUFICIENTE (poca muestra OOS).
- Límite honesto (declarado en el render): outcome = ret_30m, no un trade con
  stop/salida; regla que pase = candidata a backtest de setup, no a operarse ya.
- Tests: +5 (`tests/test_minar_ideas.py`, patrón plantado pasa / ruido no pasa /
  espejo anti-regla / poder / walk-forward). Suite **92/92**. Ruff limpio.

## Actualización 2026-07-02 (noche, 3) — Escuela del Profesor (mentoría desde cero)

Pedido del usuario: "que me explique todo lo que debo saber para empezar en el
trading y que sea mi mentor". Respuesta: `core/escuela.py`.

- **16 lecciones en 5 módulos**: M0 terreno de juego (qué es NQ/MNQ, costos y
  expectativa, riesgo de ruina) → M1 mecánica (órdenes/stop, R:R, tamaño) → M2
  lectura (sesiones, régimen, VWAP/niveles, multi-marco) → M3 proceso (tesis,
  decisión completa, proceso≠resultado) → M4 práctica deliberada (rutina, primera
  idea al harness, compuerta al dinero real). Todo el material usa la evidencia
  REAL del proyecto como ejemplos (PF 1.02, costo 1.5 pts RT, fricciones, el
  propio motor como caso de estudio).
- **Tareas verificadas contra datos** (no "marcar como leído"): 5 lecciones se
  completan solo si la DB/storage lo confirma — decisión registrada, decisión con
  stop+objetivo, decisión revisada por el loop, 3 decisiones, idea validada.
- Progreso en DB (`escuela_progreso`), espejo `Profesor/escuela.md`. CLI:
  `python -m core.escuela [leccion|completar|progreso]` o el Profesor
  (`--escuela`, `--escuela-completar`, `--escuela-progreso`). App: botones
  "🏫 Escuela: mi lección" y "✅ Completar lección" (requiere reabrir la app).
- Tests: +6 (`tests/test_escuela.py`, DB temporal). Suite **98/98**. Ruff limpio.
- El mentor "sigue aprendiendo": las lecciones apuntan a artefactos vivos
  (reporte semanal, currículo, patrones-harness) que se regeneran con datos.

## Actualización 2026-07-02 (noche, 4) — modo enseñar con conocimiento vivo

Pedido del usuario: dos modos — ATLAS aprendiendo (operar) y "modo enseñar" cuyo
contenido se amplíe solo con lo que ATLAS aprenda.

- **Modo aprendizaje** = el motor corriendo (ya activo 24/7: opera en IB paper,
  etiqueta ~400 señales/día, descubre patrones 09:00 UTC, los examina en el
  harness dom 14:30 UTC). No requiere nada del usuario.
- **Modo enseñar** (`core/escuela.py`): `sesion_estudio()` = "📰 mientras no
  estabas" (contadores de estudio del motor, apuntes de daily_lessons, hallazgos
  validados del minero) + la lección actual con **anexos de conocimiento vivo**
  (`ANEXOS`): expectativa y peor racha REALES del motor (tabla trades), resultados
  por régimen (contexto_mercado JSON por trade), pool VWAP del harness, fricciones
  del motor-alumno (decisiones autor=atlas), ideas/reglas ya examinadas. Los anexos
  se calculan AL ESTUDIAR → la misma lección dice más cuanto más aprendió ATLAS.
- Acceso: `python -m core.escuela` (default = sesión), Profesor `--ensenar`,
  botón "🏫 Modo enseñar (mi sesión)" en la app.
- Verificado con datos reales: sesión muestra 4,287 señales/100 trades, apuntes
  del diario, la anti-regla validada; anexo de régimen rinde 34 trades RANGO_LATERAL
  (crece solo cuando el motor opere otros regímenes).
- Tests: +3 (anexo aparece/desaparece según datos, racha, sesión sin datos).
  Suite **101/101**. Ruff limpio.

## Actualización 2026-07-02 (noche, 5) — material de estudio + 2 exámenes

- Cola curada de material en el vault: `RAW/articulos/material-de-estudio-2026-07.md`
  (Zarattini VWAP y Stocks-in-Play, intraday momentum, overnight drift NY Fed,
  surveys de pairs 2025, HMM). Protocolo: afirmación pre-declarada → harness.
- **Examen 1 (VWAP-trend, SSRN 4631351):** "a favor de la pendiente del VWAP" →
  NO (1/3): PF 1.12 = base exacto, p=0.47. El hallazgo de QQQ no se traslada a NQ.
- **Examen 2 (Stocks in Play, SSRN 4729284):** nuevo `vol_rel` en el generador ORB
  (vol 09:30-10:30 ÷ media 20 sesiones previas, rodante entre años) + filtro
  `vol_rel_min` en IdeaSpec (`--vol-rel-min`, Profesor `--vvol-rel-min`).
  Pre-declarado umbral único 1.5×. Resultado: **NO (0/3) e INVERTIDO** — en NQ
  los días de participación alta el ORB pierde (PF 0.54, IC95 todo negativo);
  es efecto de acciones con noticia propia, no de índices. Hipótesis espejo
  ("evitar ORB con vol_rel≥1.5") queda PRE-declarada para re-examen con datos
  nuevos — no se valida post-hoc sobre los mismos datos.
- Tests: +2 (filtro vol_rel con None fuera; _vol_primera_hora + simular_dia).
  Suite **103/103**. Ruff limpio.

## Actualización 2026-07-02 (noche, 6) — examen 3: momentum intradía

- **Tercer generador del harness**: `training/backtest_intraday_momentum.py`
  (Gao et al. JFE 2018: 1ª media hora predice la última). Pre-declarado en el
  vault ANTES de correr: r1 solo-RTH (sin gap overnight), entrada cierre 15:30
  en sign(r1), salida 15:55, sin stop, sin umbral. `--setup momentum` disponible
  en validar_idea y `--vsetup momentum` en el Profesor.
- Examen del pool con compuerta de permutación DE SIGNOS (¿supera a dirección
  aleatoria en los mismos días?): **NO — 0/3**. N=2298, PF 0.87 neto, IC95
  [−3.57, −0.36] pts, p=0.699. El efecto no existe en NQ 2019-2026.
- Balance de la cola de material: 3 exámenes, 3 NO honestos (VWAP-trend 1/3,
  Stocks-in-Play 0/3 invertido, intraday momentum 0/3). Cada NO es conocimiento
  que las lecciones de la Escuela ya pueden citar.
- Tests: +5 (`tests/test_intraday_momentum.py`). Suite **108/108**. Ruff limpio.

## Actualización 2026-07-02 (noche, 7) — verificación #5: overnight drift

- `training/analisis_overnight.py`: descomposición pre-declarada de los 8 años
  en overnight (close 15:59 → open 09:30, huecos >4d excluidos) vs intradía,
  bootstrap IC95 por componente + descriptivo por hora ET.
- **Veredicto: PARCIAL.** Overnight +20,000 pts (+4.68 pb/día, IC95 [1.17, 8.22])
  — la deriva nocturna es real, ~60% de los puntos, y la joroba 02:00-03:00 del
  NY Fed se ve clara. Pero la versión fuerte no aplica: el intradía 2019-2026
  también fue positivo (+13,612 pts, IC95 [0.29, 9.02]; años toro). El punto
  operativo para ATLAS no cambia: esa deriva no la extrae ninguna estrategia
  intradía nuestra neta de costos, y operar overnight está fuera de alcance.
- Artefacto por hora: 17:00 ET sale −5.6 pb (liquidación/pausa CME 17-18h,
  pocas velas) — no interpretar.
- Tests: +3 (`tests/test_analisis_overnight.py`). Suite **111/111**. Ruff limpio.
- Cola de material: queda #6 (diseño pairs Fase D, fondo) y #4/#7 (fondo).

## Actualización 2026-07-02 (noche, 8) — paso #6: pairs Fase D con selección

- `training/pairs_etf_faseD.py`: corrige el fallo de junio (BTC-ETH sin
  reversión) con **protocolo de selección pre-declarado**: universo de 8 pares
  por lógica económica (fijado a ciegas), datos yfinance diario 2012-2026
  (cache `storage/pairs_etf_daily.csv`), selección SOLO en train 2012-2021
  (λ<0, HL∈[5,60] y estable por mitades), veredicto SOLO en test 2022-2026 con
  regla única congelada (W=60, z 2.0/0.5, stop 20d, 0.10% par) y el estándar
  "confirmado" de junio (block-boot, control aleatorio, PF≥1.10, DSR n_trials=8).
- Resultado: la selección eligió EXACTAMENTE los clásicos (EWA-EWC, KO-PEP) y
  rechazó el control QQQ-SPY → el protocolo funciona. En test: **NO confirmado**
  — KO-PEP se rompió (PF 0.45); EWA-EWC prometedor sin poder (PF 1.27, N=34,
  IC incluye 0, DSR 0.19). Re-examen pre-declarado ~2027-07; universo y regla
  CONGELADOS (no barrer). Nota: `camino-d-pairs-etf-2026-07.md` en el vault.
- Tests: +3 (`tests/test_pairs_etf.py`, par OU sintético pasa selección y gana
  al fade; random walk rechazado; regla respetada). Suite **114/114**.

## Actualización 2026-07-02 (noche, 9) — paso #4: régimen VWAP (Lee 2025)

- Feature `cruces_vwap` en el generador VWAP (cambios de signo de cierre−VWAP
  desde 10:00 ET hasta la vela anterior a la entrada, sin lookahead) + filtro
  `cruces_max` en IdeaSpec (`--cruces-max`, Profesor `--vcruces-max`).
- Examen pre-declarado (umbral único ≤2 = "día tendencial"): **NO — 0/3**.
  N=1169/1803, PF 1.11 ≈ base, IC incluye 0, p=0.525, walk-forward se degrada
  en test (1.23→0.96). Contar cruces del VWAP no separa días para el setup.
- Cola de material COMPLETA salvo #7 (HMM vs régimen heurístico, fondo):
  6 afirmaciones examinadas hoy, 5 NO + 1 PARCIAL — cero autoengaños comprados.
- Tests: +2 (cruces=0 en día limpio; serrucho contado y filtrado). Suite **116/116**.

## Actualización 2026-07-02 (noche, 10) — paso #7: HMM como filtro de riesgo. COLA CERRADA

- `training/regimen_hmm.py`: HMM gaussiano de 2 estados en numpy puro (Baum-Welch
  con escalado, seed fija, sin deps nuevas), ajustado SOLO en train ≤2023 sobre
  retornos log diarios RTH; **asignación causal** (estado del día t = predicción
  con retornos hasta t−1; verificado por test: cambiar r_t no cambia la clase de t).
- El detector FUNCIONA (σ 0.95%/d vs 2.17%/d, persistencias 0.986/0.977), pero el
  examen pre-declarado (ORB solo en baja_vol > pool) da **NO — 1/3**: PF 1.07 ≈
  base 1.05, IC incluye 0, p=0.423. Un buen detector de volatilidad no convierte
  un setup sin edge en uno con edge.
- El módulo queda como infraestructura: candidato a RegimeAgent v2 y a la
  comparación "HMM vs heurístico" cuando haya más trades en vivo (hoy ~100).
- **Cola de material 2026-07 CERRADA (7/7):** 6 NO + 1 PARCIAL. Activos
  permanentes que dejó: 3 setups de harness (orb/vwap/momentum), 3 dimensiones
  de filtro (vol_rel, cruces_vwap, magnitud momentum), protocolo de selección
  de pares validado, analizador overnight, HMM causal. EWA-EWC en vigilancia
  (re-examen 2027-07).
- Tests: +3 (`tests/test_regimen_hmm.py`). Suite **119/119**. Ruff limpio.
