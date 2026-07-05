# Guía de uso de ATLAS — paso a paso

> Para el rumbo fusionado (2026-07-02): **un profesor, un harness, dos alumnos**
> (tú y el motor). Esta guía es TU manual de operación diaria. Horas en ET
> (hora del mercado); tu hora local es ET − 1.

---

## 0 · El mapa en un minuto

| Pieza | Qué hace | Tú la usas… |
|---|---|---|
| **Motor autónomo** | Opera en IB paper ($0 reales), aprende solo | Nunca — corre solo 24/7 |
| **App del Profesor** | Ventana flotante junto a TradingView: coaching, diario, escuela | Todos los días |
| **Escuela** | Curso de 20 lecciones desde cero (hasta cuenta fondeada), con tareas verificadas | Al empezar, a tu ritmo |
| **Harness ("valida mi idea")** | Examina una intuición contra 8 años de datos | Cuando notes un patrón |
| **Vault Obsidian** (`C:\ATLAS-Knowledge`) | Todo lo aprendido, en notas legibles | Para leer y repasar |

---

## 1 · Arranque (una sola vez, o tras apagar el PC)

1. **ATLAS de fondo**: normalmente ya está corriendo. Si no (o tras reiniciar el
   PC): doble clic a `start_atlas.bat`. Verás en `storage\atlas.log` la línea
   `Broker 'ib_paper' conectado`.
2. **App del Profesor**: doble clic a `start_profesor_app.bat`. Se abre la
   ventana flotante "🎓 Profesor ATLAS" — déjala al lado de tu gráfico.
3. Nada más. IB Gateway lo levanta el propio `start_atlas.bat` si hace falta.

> ⚠️ Si reinicias ATLAS con la app abierta, la app se cierra (mata todos los
> Python). Reábrela con `start_profesor_app.bat`.

---

## 2 · Tu primera semana: la Escuela (30-40 min/día)

La Escuela te lleva de cero hasta el camino a la cuenta fondeada (módulo 5). En la
app, pestaña **🎓 Escuela**:

1. Botón **"🏫 Modo enseñar — mi sesión de estudio"** → verás:
   - *"📰 Mientras no estabas"*: lo que el motor aprendió desde tu última sesión.
   - Tu **lección actual** con "conocimiento vivo" (datos reales del sistema
     incrustados en la lección).
2. Lee la lección. Si es teórica → botón **"✅ Completar lección"** y sigue.
3. Si tiene **📌 TAREA**, hazla primero (p. ej. "registra tu primera decisión").
   Al pulsar "Completar", la Escuela **verifica contra tus datos reales** — no
   puedes saltártela marcando "leído".
4. Ritmo sugerido: 2-3 lecciones/día. Los módulos M0-M2 son teoría (van rápido);
   M3-M4 son práctica (al ritmo de tus tareas); M5 es el juego específico de las
   cuentas fondeadas (trailing drawdown, consistencia, simulacro verificado).

Por consola (equivalente): `venv\Scripts\python -m core.escuela` (sesión),
`... completar`, `... progreso`.

---

## 3 · Rutina diaria de mercado (lun-vie, desde la lección 3.1)

**Antes de la apertura (09:00-09:30 ET):**
1. Mira la app: régimen del día, rango, coaching. 2 minutos.
2. Formula tu lectura del día en UNA frase (mental o escrita).
3. Si a las 09:25 ET no registraste nada, el **nudge de Telegram** te lo
   recordará — es tu mentor tocándote el hombro.

**Cada vez que sientas el impulso de operar (o de no operar):**
1. En la app, sección **🧪 Evalúa tu propuesta**:
   - Dirección (BUY/SELL), **Stop** (dónde queda invalidada), **Obj** (objetivo),
     y tu **tesis en una frase** (nombra tu nivel de referencia: VWAP, máximo
     previo, rango…).
2. Botón **Evaluar** → el Profesor te devuelve las **fricciones** ANTES de que
   cuesten dinero (contra-tendencia, ruptura en rango, hora muerta, tesis vaga…).
3. La decisión queda en tu diario — **también si decides NO operar**: registrar
   la lectura sin trade es práctica igual de válida.
4. Opera (o no) en tu plataforma. ATLAS no ejecuta por ti: el criterio es tuyo.

**Al cierre (o al día siguiente):**
- Botón **"🔁 Revisar mis decisiones"** → el learning loop juzga cada decisión
  contra lo que el mercado hizo después (MFE/MAE, cuadrante proceso×resultado)
  y te da la lección. (También corre solo cada ~15 min.)

> Regla de oro del diario: **3+ decisiones registradas por semana** o el reporte
> no tiene de qué enseñarte. Volumen pequeño, intención completa.

---

## 4 · Rutina semanal (domingo, 15 min)

Llega solo por Telegram (o botones en la app, pestaña **🎓 Escuela**):

1. **📈 Reporte semanal** — tus patrones de proceso: cuadrantes, % contra-tendencia,
   R:R promedio, fricciones recurrentes y el **foco de la semana** (1-3 mejoras
   concretas salidas de TUS datos).
2. **🎓 Currículo** — progreso por habilidad (8 habilidades, no PnL) y cuál
   trabajar ahora.
3. Curiosidad sana: el boletín del motor con `--reporte --autor atlas` (o en el
   vault `Profesor/reportes-atlas.md`) — ver al profesor corregir al bot enseña
   el marco sin arriesgar nada.
4. El domingo 14:30 UTC el **minero** examina los patrones del motor: resultado
   en `Patrones/patrones-harness.md` del vault.

---

## 5 · Cuando notes un patrón: "Valida mi idea" (el laboratorio)

Ejemplo: *"me parece que los retrocesos al VWAP con extensión grande funcionan
mejor los jueves"*.

1. **ANTES de mirar más datos**, escribe la idea (pre-declararla es lo que
   mantiene el p-valor honesto).
2. En la app: pestaña **🧪 Evaluar** → botón **"🔬 Valida mi idea"** → formulario:
   - **Setup**: `orb` (ruptura de apertura), `vwap` (retroceso a VWAP) o
     `momentum` (1ª→última media hora).
   - Filtros: lado, días, a favor/en contra, magnitud, vol. relativo (orb),
     cruces VWAP (vwap). Vacío = no filtra.
3. **Examinar** → 1-2 min la primera vez (simula 8 años). Veredicto:
   - **SÍ (3/3)** — edge candidato: se celebra… y se re-verifica antes de creerlo.
   - **PROMETEDOR (2/3)** — vigilar con más muestra. No se opera.
   - **NO / INSUFICIENTE** — la respuesta más frecuente y la más valiosa: te
     ahorraste meses de operar ruido.
4. El resultado queda en `Profesor/valida-idea-*.md` del vault.

> ⚠️ **UNA idea por examen.** Si pruebas 10 variantes y te quedas la que pasa,
> el harness te lo advertirá: eso es data snooping y fabrica edges falsos.
> Referencia humilde: de 7 afirmaciones de papers publicados que examinamos el
> 2026-07-02, **ninguna** sobrevivió entera en NQ.

---

## 6 · Lo que ATLAS hace solo (no requiere nada de ti)

| Cuándo | Qué |
|---|---|
| Cada minuto | El motor evalúa el mercado y opera en IB paper si hay señal |
| Cada ~15 min | Learning loop revisa decisiones (tuyas y del motor) |
| 08:45 UTC | Lección diaria automática del mercado |
| 09:00 UTC | Descubridor de patrones (árbol sobre contrafactuales) |
| 09:25 ET lun-vie | Nudge de práctica por Telegram si no registraste nada |
| Dom 13:00-14:30 UTC | Reporte semanal → currículo → filtros → **minero al harness** |
| Al arrancar | Catch-up de jobs perdidos + reconciliación de posiciones |

---

## 7 · Qué NO hacer (las tres reglas de la casa)

1. **Nada de dinero real.** La compuerta está escrita en `docs/rumbo.md`: solo
   cuando un edge — tuyo o del motor — pase las 3 compuertas del harness Y tu
   proceso lo respalde (lección 4.3 de la Escuela).
2. **No juzgues decisiones por el resultado.** Ganar con mal proceso (⚠️ suerte)
   es el cuadrante más peligroso del reporte. El objetivo es proceso sólido.
3. **No barras el harness.** Una corazonada = un examen. El "NO" también es
   conocimiento (el motor ya coleccionó siete).

---

## 8 · Chuleta de comandos (por si prefieres consola)

```bat
:: dentro de C:\trading-agents, con venv\Scripts\python
python -m core.escuela                      :: modo enseñar (sesión de estudio)
python -m core.escuela completar            :: completar lección (verifica tarea)
python -m core.profesor_tiempo_real --evaluar BUY "tesis" --stop 29350 --target 29500
python -m core.profesor_tiempo_real --revisar
python -m core.profesor_tiempo_real --reporte --dias 7
python -m core.profesor_tiempo_real --curriculo
python -m core.profesor_tiempo_real --validar "mi idea" --vsetup vwap --vdias jue
python -m core.profesor_tiempo_real --reporte --autor atlas   :: boletín del motor
python -m training.minar_ideas              :: examen de patrones del motor, a mano
```

---

## 9 · Las compuertas (cómo se avanza)

- **Fase A (práctica diaria):** 2 semanas de decisiones registradas y revisadas.
- **Fase B (currículo):** habilidades cubiertas + fricciones a la baja en el reporte.
- **Fase C (harness):** al menos UNA intuición real tuya con veredicto limpio.
- **Cuenta fondeada:** edge validado (tuyo o del motor) + proceso demostrado +
  frenos escritos + empezar con 1 micro. Hasta entonces: paper.

*Empieza hoy: abre la app, pulsa "🏫 Modo enseñar" y lee la lección 0.1 (5 min).*
