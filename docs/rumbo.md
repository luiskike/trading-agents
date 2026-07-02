# Rumbo del proyecto ATLAS

> Documento canónico de dirección. Si otro doc contradice a este, **manda este**.
> Decidido 2026-06-27. Revisar cuando cambien la motivación o las compuertas.

## Norte (una frase)

**ATLAS es un sistema de entrenamiento honesto para volver buen trader de NQ al
usuario humano.** No es un bot que gana dinero solo; es un entrenador + un
laboratorio de validación.

- **Motivación del usuario:** *aprender a operar él mismo* (volverse buen trader
  discrecional). El edge lo desarrolla la persona, no el bot.
- **Estructura elegida:** *híbrido Profesor + harness* — el Profesor es la cara de
  uso diario, el harness es la columna de validación debajo, y hay un carril lento
  de investigación de edge propio en paralelo.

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

## Los carriles (y su prioridad)

| Carril | Rol | Prioridad |
|--------|-----|-----------|
| **Profesor en tiempo real** | Cara de uso diario: enseña contexto y razonamiento, **NUNCA predice**. App de escritorio junto a TradingView + learning loop que juzga el PROCESO. | **Primario** |
| **Harness honesto** | Columna de validación: convierte una intuición del humano en un "sí/no" con rigor antes de confiar en ella. | **Soporte (primario)** |
| **Investigación de edge propio** | Carril lento de fondo: market-neutral / fuentes de datos alternativas; solo asciende a primer plano si cruza TODAS las compuertas pre-fijadas del harness. | **Lento / fondo** |
| **Auto-trader → cuenta fondeada (Apex/Tradeify)** | Objetivo de diseño **DORMIDO**. Se reactiva **solo** si la investigación produce un edge validado por el harness. Doc: `roadmap_apex.md` (marcado dormido). | **Congelado** |

**Principio rector no negociable:** el Profesor enseña contexto y razonamiento,
**nunca predice dirección** — porque probamos que decir "compra" sería mentir con
falsa confianza.

## Qué pasa con el motor que corre hoy

El motor (`background_engine`, modo `aprendizaje`, simulado) **deja de entenderse
como "recopilar trades etiquetados para entrenar un modelo direccional"** (hipótesis
muerta). Su valor ahora es:

- **Alimentar al Profesor** con contexto vivo (régimen, sesión, niveles, tendencia
  multi-marco) desde los agentes existentes.
- Mantener **caliente** la infraestructura autónoma (feed, Obsidian, alertas).

No se borra nada; se **reencuadra**. El auto-trade de órdenes simuladas direccionales
es ruido para el norte actual y puede silenciarse/ignorarse sin perder la infra.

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
- [ ] Usarlo con una intuición REAL tuya (no de prueba) y registrar el sí/no en el vault.
- **Compuerta:** al menos una intuición tuya pasada por el harness (sí o no limpio).

### Fase D — Carril lento de investigación *(fondo)*
- [ ] Mantener market-neutral / datos alternativos a fuego lento; solo promover si
      cruza TODAS las compuertas pre-fijadas.

### DORMIDO — Cuenta fondeada
Congelado hasta que la Fase C/D produzca un edge ejecutable validado. `roadmap_apex.md`
se conserva como plan "si/cuando", marcado dormido.

## Higiene para quitar la incoherencia *(hecho 2026-06-27)*
- [x] README reescrito: "rumbo = entrenar al humano", auto-trading dormido.
- [x] Este `docs/rumbo.md` como fuente de verdad.
- [x] `roadmap_apex.md`: cabecera "⏸️ DORMIDO — ver rumbo.md" (ya presente, verificado 2026-07-02).
