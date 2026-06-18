# 🗺️ Plan de desarrollo — Profesor ATLAS (continuar mañana)

> Etapa actual: ATLAS reconvertido a **profesor en tiempo real** que enseña a operar NQ
> (contexto + razonamiento, **nunca predice**). El edge propio vendrá del criterio que
> desarrolles; cuando tengas una hipótesis, se valida con el harness honesto.

---

## ✅ Hecho (sesión 2026-06-18)
- Profesor en tiempo real: coaching en vivo + checklist socrático + **learning loop**
  (decisiones → revisión proceso×resultado). Probado 14/14.
- Canales: **app de escritorio** (`start_profesor_app.bat`, ventana flotante) + Telegram (push).
- **Visión de gráficos** (`core/profesor_vision.py`): subir foto → enseña a leerla (opt-in, API Claude).
- Higiene: `ruff.toml`, `.pre-commit-config.yaml`, CI (`.github/workflows/ci.yml`),
  `.gitignore` de CSV cripto. `anthropic` añadido a requirements.

---

## 🎯 Mañana — en orden de prioridad

### 1. Activar la visión de gráficos (rápido, alto valor)
- [ ] `venv\Scripts\activate` → `pip install anthropic`
- [ ] Añadir `ANTHROPIC_API_KEY=sk-...` en `.env` (la API de Claude cuesta por uso — empieza con poco).
- [ ] Probar: `python -m core.profesor_vision <ruta a una captura de TradingView>`
- [ ] Probar el botón **📷 Subir foto** en `start_profesor_app.bat`.
- [ ] Si el coste preocupa: el modelo es `claude-opus-4-8`; se puede bajar a `claude-sonnet-4-6`
      (más barato) en `core/profesor_vision.py` (constante `MODELO`) si la calidad alcanza.

### 2. Migrar `ib_insync` → `ib_async` (TOCA TRADING EN VIVO — con IB encendido)
> ⚠️ No se hizo en sesión porque cambia la conexión al broker y necesita probarse con tu
> IB Gateway corriendo. `ib_async` es drop-in (misma API), pero hay que verificar en vivo.
- [ ] `pip install ib_async` (convive con ib_insync; no rompe nada al instalar).
- [ ] **Imports reales a cambiar (localizados 2026-06-18, solo 2):**
      - `core/ib_connector.py:11` → `from ib_insync import IB, Future, MarketOrder`
      - `tools/test_ib_conexion.py:6` → `from ib_insync import IB, Future, util`
      `ib_async` es drop-in (misma API) → cambiar `from ib_insync import …` por
      `from ib_async import …` en esas 2 líneas.
- [ ] **String del logger (menor, no rompe):** `core/background_engine.py:51`
      `logging.getLogger("ib_insync.ib")` → `"ib_async.ib"` (para seguir silenciando el ruido).
- [ ] El resto de menciones a `ib_insync` son comentarios/docstrings (background_engine.py
      49/231/402/1622, ib_connector.py 1/17) — no requieren cambio funcional.
- [ ] **Probar con IB Gateway encendido**: arrancar ATLAS, confirmar conexión, datos frescos,
      y que `check_open_trades` no se cuelga (ver [[project_bugs_fixed]] — bugs históricos de threading).
- [ ] Si algo falla, revertir el import (ib_insync sigue instalado). Commit solo si funciona en vivo.
- [ ] Al terminar, quitar `ib_insync` de requirements y poner `ib_async`.

### 3. Desplegar la higiene de ingeniería
- [ ] `pip install pre-commit ruff` → `pre-commit install`
- [ ] `ruff check . --fix` y revisar lo que arregla (no aceptar a ciegas en código de trading).
- [ ] `ruff format .` (revisar el diff antes de commitear).
- [ ] Formalizar pruebas: mover lo que ya validamos a `tests/` (el test de los 4 cuadrantes
      del learning loop es un buen `tests/test_profesor.py`).

### 4. Commits pendientes (limpiar el árbol)
- [ ] Commit de la **investigación de alpha** (`training/backtest_*.py` + `storage/backtest_*.json`).
      Los CSV de cripto ya están en `.gitignore` → no se subirán.
- [ ] Revisar `config.yaml` (cambio previo ajeno al profesor) — decidir si commitear o revertir.

---

## 🔭 Siguientes fases (semanas)

### Fase A — Profundizar el profesor
- [ ] Enlazar `diario-decisiones` con el auto-trade existente (comparar tu razonamiento vs el del bot).
- [ ] Enriquecer heurísticas didácticas según lo que sientas operando (más patrones, más niveles).
- [ ] Dashboard: gráfico de velas embebido junto al coaching (que no dependas de TradingView).

### Fase B — Inspiración de journals OSS (ver [[reference_herramientas_profesionalizar]])
- [ ] Estudiar **Deltalytix** (journal con agentes IA) y **TradeNote** para ideas de analítica/UX
      del diario: curva de equity de tus decisiones, métricas por régimen, por cuadrante proceso×resultado.

### Fase C — Hacia tu propio edge (cuando tengas criterio)
- [ ] Cuando una corazonada se repita, formúlala como hipótesis y pásala por el harness
      (DSR + permutación + bootstrap + control de azar + OOS). Si sobrevive → algo real.
- [ ] Recordar la lección clave: el edge nace de una ventaja estructural real, no de tunear
      parámetros ni de una herramienta mágica. Medir la ventaja, no inventarla.

---

## 🧭 Principios (no olvidar)
1. El profesor **enseña, nunca predice** — las señales OHLCV no tienen edge (probado 6× en NQ/cripto).
2. **Juzgar el proceso, no el resultado.** Buen plan que pierde > mal plan que gana.
3. Esta etapa **no es para ganar dinero** — es para desarrollar criterio. El dinero viene después.
4. Ninguna herramienta/broker da edge; o existe una ineficiencia real, o no existe.
