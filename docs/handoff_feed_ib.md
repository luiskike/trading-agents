# Handoff — Bug del feed de precio IB (2026-06-26)

> Para retomar mañana. Estado: **diagnóstico cerrado + dos fixes aplicados y testeados**;
> falta **verificar en vivo tras reiniciar ATLAS** (el proceso en marcha no recoge cambios
> de código hasta reiniciarse).

## TL;DR

- El cuelgue **cross-thread** que describía la memoria (`project_migracion_ib_async`) **YA
  estaba arreglado** por el commit `a416961` (2026-06-19): el conector usa un hilo "IB-loop"
  dueño del event loop. La memoria quedó desactualizada en ese punto.
- El bug **vivo** es otro: tras el primer tropiezo de IB, la **reconexión falla siempre**
  con `API connection failed: TimeoutError()`, así que ATLAS se queda en yfinance.
- Causa raíz: la reconexión reutiliza el **mismo clientId** (`os.getpid() % 999 + 1`,
  constante por proceso). IB Gateway aún no liberó ese clientId de la conexión recién
  cerrada → timeout. Bucle cada ~25 min sin recuperarse.

## Evidencia (storage/atlas.log)

- `IBConnector: conectado` y `yfinance_loader: IBConnector registrado` → **119 veces**.
- `suscripcion persistente MktData` → **3**; `IB precio inicial` → **7**.  (Casi todas las
  reconexiones fallan antes de suscribir el precio.)
- `API connection failed: TimeoutError()` recurrente cada ~25 min en horario de mercado.
- `yfinance` → ~617 menciones (ATLAS corriendo con yfinance gran parte del tiempo).

## Cadena del fallo

1. IB se desconecta / no conecta → precio cae a yfinance.
2. `BackgroundEngine.run_cycle`: detector **[FREEZE]** (`background_engine.py` ~521-564).
   Si el precio no cambia 20 ciclos (~20 min) **en horario de mercado**, llama a
   `_reconectar_ib()`.
3. `_reconectar_ib` → `desconectar()` (para el loop) + `_inicializar_ib()` → crea un
   `IBConnector` nuevo con **el mismo clientId** → `conectar()` → **TimeoutError**.
4. El retry de `conectar()` solo cubría Error 326 por **texto**; el TimeoutError trae `str`
   **vacío**, así que no entraba al retry → devolvía False de inmediato.
5. Sigue en yfinance → sigue congelado → se repite. El feed IB no se recupera nunca.

## Qué cambié hoy (commit de esta sesión)

Archivo `core/ib_connector.py`:

1. **Guarda de obsolescencia (staleness)** — seguro, alto valor:
   - `_precio_ts` se actualiza con `time.monotonic()` en cada tick válido del polling.
   - `obtener_precio()` devuelve `None` si el último tick es más viejo que
     `_PRECIO_MAX_EDAD_S = 30s`. Así, si el polling muere o la conexión queda muda, el
     consumidor cae a **yfinance fresco** en vez de operar sobre un **feed IB congelado**.

2. **Rotación de clientId en reconexión** — la causa raíz:
   - Nuevo helper puro `_siguiente_client_id(cid) -> (cid % 999) + 1`.
   - El bucle de `conectar()` ahora detecta timeout **por tipo** (`isinstance(exc,
     TimeoutError)`, cubre asyncio/concurrent en 3.11+), no por texto, y **rota el clientId**
     antes de cada reintento. Una reconexión inmediata ya no choca con el id no liberado.

Tests: `tests/test_ib_feed.py` (5 casos, lógica pura) — staleness y rotación. 9/9 verdes
(con los de front_month), ruff limpio.

## Pendiente para MAÑANA

1. **Verificar en vivo** (lo único sin probar — necesita reinicio):
   - Reiniciar ATLAS: `start_atlas.bat` (o el flujo habitual). Confirmar IB Gateway en :4002.
   - En `storage/atlas.log` esperar: `IBConnector: conectado` → `suscripcion persistente`
     → `IB precio inicial: <precio>`.
   - **Forzar/observar una reconexión** en horario de mercado y confirmar que ahora
     **recupera** (ver `reintento ... con clientId N`) en vez de quedarse en TimeoutError.
   - Confirmar que `precio_actual_nq` usa IB (subir log a DEBUG un rato, o añadir un log INFO
     temporal en `data/yfinance_loader.py:48`).
2. **Polling auto-sanable — HECHO (2026-06-26).** `_price_poll` se reescribió como
   supervisor: bucle externo `while isConnected()` que (re)suscribe `reqMktData`; si la
   lectura del ticker cae con una excepción y la conexión sigue viva, **re-suscribe y
   continúa** en vez de morir en silencio. Solo termina cuando la conexión IB se cae de
   verdad (entonces el FREEZE de BackgroundEngine reconecta). El validador de precio se
   extrajo a `_precio_valido()` (puro, testeable). Tests: `tests/test_ib_feed.py` añade
   3 casos (validador + termina-si-cae + re-suscribe-con-conexión-viva). 8/8 verdes, ruff
   limpio. **Igual que la rotación de clientId, falta verlo en vivo.**
3. **`os.getpid() % 999 + 1` puede colisionar** con otro proceso (p.ej. una segunda ATLAS o
   el dashboard) usando el mismo clientId base. La rotación lo mitiga en reconexión, pero el
   primer arranque sigue con id fijo. Valorar un id base configurable por proceso.
4. **Limpiar la memoria desactualizada:** `project_migracion_ib_async` afirma que el bug
   cross-thread sigue "SIN arreglar" — corregido hoy en el índice de memoria.

## Notas de contexto

- Reiniciar ATLAS mata procesos Python viejos (`start_atlas.bat` hace `taskkill`), así que
  hacerlo libera clientIds y da un arranque limpio.
- El feed de **velas 1m** (lo que el log llama "usando velas 1m (N min de antigüedad)") es
  una ruta DISTINTA del precio tick: se descarga aparte y su antigüedad alta es normal con
  mercado cerrado. No confundir con el bug del feed IB (que es el precio tick).
