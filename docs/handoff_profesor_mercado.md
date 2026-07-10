# Handoff — Profesor ATLAS: pulido a producto de mercado

**Fecha:** 2026-07-09
**Objetivo del usuario:** perfeccionar la app de escritorio del Profesor ATLAS para sacarla
al mercado — lo más funcional, visualmente atractiva y fácil de usar posible.

## Contexto estratégico (por qué el Profesor)

El usuario busca **ingresos automatizados**, preferentemente **sin coste inicial**, con la
infraestructura existente. Decisiones tomadas en la sesión (vía preguntas):
- Modelo: **ingreso pasivo/automatizado** (no servicios por horas).
- Exposición: **no-público** (sin marca personal ni construir audiencia).
- Ética: indiferente, pero **se mantiene la línea honesta** (nada de vender señales/estrategias
  sin edge — es lo que el propio harness del proyecto ya rechazó).

Verdad de partida asumida: **el sistema de trading NO tiene alpha** (ver `[[project_redireccion_market_neutral]]`).
El activo monetizable NO es el bot, sino el **Profesor** (educación honesta: enseña contexto y
razonamiento, NUNCA predice) + la capacidad de construir sistemas fiables.

El usuario eligió **pulir la app de escritorio** (customtkinter) en vez de reconstruir en web.

### ⚠️ Bloqueador conocido para vender a TERCEROS (pendiente, no resuelto)
El coaching en vivo lee de `data.db` (`agent_outputs` + `market_data`), que **rellena el motor
ATLAS personal corriendo 24/7**. Un cliente no puede correr esto tal cual. Para vender a extraños
habría que **desacoplar**: exponer el contexto de coaching de NQ (que es UNIVERSAL, no por-usuario)
como una API hospedada (reutilizar `tools/mcp_atlas_server.py` + un endpoint) y que el cliente use
una app fina. Para uso propio/demo, pulir tal cual tiene sentido. **Anotar antes de "vender".**

## Roadmap de pulido (7 items)

| # | Item | Estado | Commit |
|---|------|--------|--------|
| 1 | Gráfico de velas en vivo (con rango + precio dibujados) | ✅ HECHO | efe1a97 |
| 2 | Diálogos temáticos (CTkMessagebox, reemplaza tkinter.messagebox) | ✅ HECHO | efe1a97 |
| 3 | Tooltips (CTkToolTip) en controles clave | ✅ HECHO | efe1a97 |
| — | Limpieza de ~75 emoji rotos (tofu en Consolas) → texto | ✅ HECHO | efe1a97 + 586476b |
| 4 | Ajustes in-app (API keys visión + Telegram, sin editar .env) | ✅ HECHO | 6a198b1 |
| 5 | Diagnóstico de arranque (Estado del sistema) + onboarding 1ª vez | ✅ HECHO | 586476b |
| 6 | Empaquetar a `.exe` (PyInstaller + icono, lee datos vivos vía ATLAS_HOME) | ✅ HECHO | d9df4d7 |
| 7 | Pulido ventana Win11 (barra de título oscura sin costura, pywinstyles) | ✅ HECHO | 6b4514c |

**ROADMAP COMPLETO (7/7).** El siguiente paso NO es más pulido, sino el **desacoplamiento del
backend** (bloqueador de arriba) si se quiere vender a terceros.

Todo lo hecho está **commiteado y pusheado** a `origin/main` (github.com/luiskike/trading-agents).

## Qué se construyó (dónde está)

Archivo principal: **`ui/profesor_app.py`** (clase `ProfesorApp`). Se lanza con
`python -m ui.profesor_app` o `start_profesor_app.bat`. Ventana 500x920, 4 pestañas
(En vivo · Evaluar · Escuela · Visión). Paleta y fuentes: constantes al inicio del archivo
(`BG`, `SURF`, `CARD`, `ACC`, `OK`, `DOWN`, `WARN`, etc.).

- **Gráfico (#1):** `_construir_grafico()` + `_actualizar_grafico()`. matplotlib TkAgg embebido,
  velas manuales (verde/rojo) de `market_data` interval='1m' (últimas 90), con líneas de rango
  (punteadas) y precio (acento). Defensivo: si falta matplotlib (`_CHART_OK=False`), la app sigue.
- **Diálogos/tooltips (#2/#3):** `_dialogo(titulo, msg, icono, parent)` usa CTkMessagebox con
  fallback a `tkinter.messagebox`. `_tip(widget, msg)` añade CTkToolTip. Flag `_EXTRAS_OK`.
- **Ajustes (#4):** botón "Ajustes" → `on_ajustes()`. Helpers `_env_dict()` (lee) y
  `_escribir_env(cambios)` (escribe `_ENV_FILE` = `.env` del repo, **preservando otras claves**).
  Aplica visión en caliente recreando `ProfesorVision`. Botón "Probar Telegram".
- **Diagnóstico (#5):** botón "Estado" → `on_estado()`; `_diagnostico()` devuelve checks
  (Motor/DB/Visión/Telegram) con nivel ok/warn/bad. `_primera_vez()` auto-abre el panel la 1ª vez
  (marca `_MARKER` = `~/.profesor_atlas_seen`).

Dependencias nuevas (en `requirements.txt`): `mplfinance==0.12.10b0`, `CTkMessagebox==2.7`,
`CTkToolTip==0.9`. (matplotlib ya estaba.)

Núcleo sin cambios de lógica; solo se limpiaron emoji en `core/profesor_tiempo_real.py`,
`core/escuela.py`, `core/atlas_profesor.py`, `core/profesor_vision.py` (afecta también el texto
que va a Telegram: mismo contenido, sin emoji).

## Cómo verificar la UI (IMPORTANTE — no-obvio)

Capturar esta app CTk desde OTRO proceso (EnumWindows por título) es **poco fiable**: CTk aplica
la geometría real del SO con retraso y quedan ventanas fantasma de 160x28. El método FIABLE es
**en el mismo proceso**, capturando por `root.wm_frame()`. Ya está empaquetado:

```
venv\Scripts\python.exe tools\cap_profesor_ui.py salida.png [main|ajustes|estado]
```
(si se corre desde otra carpeta: `set PYTHONPATH=C:\trading-agents`). Requiere pywin32 + Pillow.

## Siguiente sesión: cómo hacer #6 y #7

### #7 — Pulido ventana Win11 ✅ HECHO (commit 6b4514c)
- `pywinstyles==1.8` en requirements. Helper `_estilo_ventana(win)` aplica
  change_header_color(BG) + change_title_color(FG) + change_border_color(BORD) a la ventana
  principal y a los 3 paneles. NO se usó mica (chocaría con las superficies sólidas).
- LECCIÓN CLAVE: `_estilo_ventana` debe ir SIEMPRE diferido con `after(150)`. Si se llama antes de
  que la ventana esté realizada, pywinstyles fuerza un `update()` prematuro y deja un marco
  fantasma de 160x28 (el cliente queda bien a 500x920 pero `wm_frame()` apunta al fantasma).
- OJO al verificar: `wm_frame()` es RACY con esta app (a veces da 516x959, a veces el fantasma
  160x28) — NO es culpa de pywinstyles (bloquear el import da el mismo comportamiento). El
  capturador fiable para el marco es sondear la ventana grande en un proceso aparte (ver
  `scratchpad/cap_poll.py` del handoff, o filtrar por altura>600 en EnumWindows).

### #6 — Empaquetar a `.exe` ✅ HECHO (commit d9df4d7)
- **Reconstruir:** `build_profesor.bat` (comando PyInstaller reproducible) → salida en
  `dist\ProfesorATLAS\ProfesorATLAS.exe` (onedir, sin consola). dist/build/*.spec están gitignoreados.
- **Entry point:** `run_profesor.py` fija `ATLAS_HOME` al repo real cuando corre congelado, para
  que la app lea los datos VIVOS (`storage/trading.db`, `.env`). El override `ATLAS_HOME` está en
  data/db.py, core/escuela.py, core/profesor_vision.py, core/telegram_notifier.py, ui/profesor_app.py
  (retrocompatible: sin la variable, comportamiento idéntico).
- **Superficie real de rutas:** el runtime del Profesor solo necesita `storage/` y `.env` (lee las
  salidas de agentes de la DB, NO carga config.yaml ni los agentes vivos) → por eso bastó el override
  en 5 archivos y no hubo que tocar todo el árbol de `Path(__file__)`.
- **Gotchas usados:** `--collect-all` de customtkinter/CTkMessagebox/CTkToolTip/mplfinance/pywinstyles;
  `--hidden-import` de matplotlib.backends.backend_tkagg, PIL._tkinter_finder, core.escuela,
  core.curriculo, training.validar_idea; `--exclude-module tensorflow/keras/torch` (no los usa el
  Profesor y pesan cientos de MB). Icono: `assets_icon.ico` (generado con PIL).
- **Verificado:** arranca por doble clic y muestra NQ/gráfico/coaching en vivo leyendo la trading.db
  del repo. Como sigue acoplado a la DB local, el .exe vive EN esta máquina junto al repo.

## Relacionado
- `[[project_profesor_mercado]]` (memoria de esta sesión)
- `[[project_profesor_app_ui]]` (rediseño previo de la UI, commit 29dfeac)
- `[[project_profesor_tiempo_real]]`, `[[project_profesor_vision_nvidia]]`
- `[[project_rumbo]]`, `[[project_redireccion_market_neutral]]` (por qué el Profesor y no el bot)
