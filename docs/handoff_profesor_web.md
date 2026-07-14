# Profesor web — guía de uso y despliegue (Hitos 1-3)

El Profesor vive en el navegador: gráfico de NQ en vivo, coaching, propuestas
de entrada del Profesor, formulario "Tu idea" y la Escuela completa.

## Uso diario (solo en este PC)

Doble clic a `arrancar_profesor_web.bat` → abre http://127.0.0.1:8765.
Sin clave configurada, el servidor SOLO acepta conexiones de este PC.

## Acceso desde el teléfono / otro PC de tu red (Hito 3)

1. **Define la clave de acceso** en `.env` (ya existe la línea vacía):

   ```
   PROFESOR_WEB_CLAVE=una-clave-larga-que-solo-tu-sepas
   ```

2. **Permite el puerto en el firewall** (una sola vez, en una consola como
   administrador — hazlo tú, es un cambio de seguridad del sistema):

   ```
   netsh advfirewall firewall add rule name="Profesor ATLAS web" dir=in action=allow protocol=TCP localport=8765
   ```

3. Arranca con `arrancar_profesor_web_red.bat` (usa `--host 0.0.0.0`).
   El arranque imprime la URL para tu red, p. ej. `http://192.168.1.34:8765`.

4. En el teléfono: abre esa URL → página de acceso → tu clave → listo.
   La sesión dura 30 días (cookie firmada HMAC, HttpOnly).

Protecciones incluidas:
- Sin `PROFESOR_WEB_CLAVE` el servidor se NIEGA a arrancar en `0.0.0.0` y
  rechaza cualquier request que no venga de localhost.
- Login con límite de 5 intentos/minuto por IP.
- WebSocket también exige sesión (cierra 4401 sin ella).

## Acceso desde fuera de casa (internet)

La app habla HTTP plano: en tu red local está bien, pero para internet hace
falta TLS. La vía sin pagar y sin abrir puertos del router: un túnel.

- **Cloudflare Quick Tunnel** (gratis, sin cuenta): descarga `cloudflared.exe`
  de https://github.com/cloudflare/cloudflared/releases y corre
  `cloudflared tunnel --url http://127.0.0.1:8765`. Te da una URL https
  pública temporal (cambia en cada arranque). Con cuenta gratuita de
  Cloudflare puedes hacer el túnel permanente con dominio fijo.
- Mantén SIEMPRE la clave configurada si hay túnel activo.

## Multi-usuario (Hito 4)

La app ya distingue alumnos. Modelo:

- **Dueño** = usuario_id 0. Entra con la clave maestra (`PROFESOR_WEB_CLAVE`),
  ve SUS decisiones y su progreso (los de tu práctica personal + el motor). En
  este PC sin clave (localhost) entras directo como dueño, sin login.
- **Alumnos** = usuario_id ≥ 1. Se registran con nombre + contraseña desde la
  página de acceso ("Crear cuenta"). Cada uno ve SOLO sus decisiones y su
  progreso de la Escuela. Contraseñas con PBKDF2-HMAC-SHA256 (200k iteraciones,
  salt por usuario) en la tabla `usuarios`.

Aislamiento: `decisiones_profesor` y `escuela_progreso` llevan `usuario_id`
(0 = dueño). El feed de mercado, el coaching y las propuestas del Profesor son
**compartidos** (datos públicos de NQ); lo privado por alumno son sus ideas y su
avance. El diario de Obsidian y el harness siguen siendo SOLO del dueño.

Registro abierto por defecto. Para cerrarlo (que nadie se dé de alta solo y tú
crees las cuentas / lo gates tras un pago): `PROFESOR_WEB_REGISTRO=0` en `.env`.
Con un túnel público, considera cerrarlo o ponerlo tras cobro.

## El cerebro completo alimenta cada decisión (Hito 5)

Todo lo que el motor recopila se usa para dar fundamento, y cada decisión del
dueño vuelve al cerebro:

- **Pestaña "Fundamento"** (`/api/fundamento`): agrega el régimen actual, el
  sentimiento de noticias (`market_sentiment`), la lección diaria
  (`daily_lessons`), el conocimiento del vault por régimen (qué funciona/falla,
  vía `ObsidianConsultor.contexto_regimen`) y —solo dueño— el perfil del motor
  (`trader_profile`).
- **"Tu idea" enriquecida**: al evaluar una idea, además de las fricciones se
  muestra el *fundamento del cerebro* para esa dirección+régimen: rendimiento
  histórico (`rendimiento_regimen`) y patrón similar con su lección
  (`patron_similar`).
- **Vuelta al cerebro de Obsidian**: cada decisión del **dueño** escribe una
  nota enlazada en `Profesor/decisiones/dec-*.md` (frontmatter + wikilinks a
  `[[regimen-...]]` y `[[diario-decisiones]]`, con tesis, fundamento y
  fricciones). Alumnos (uid≥1): solo DB, nunca tocan el vault del dueño.

Datos compartidos (públicos): fundamento, feed, coaching, propuestas. Privado
por alumno: sus ideas y su progreso. El vault y el perfil del motor son del dueño.

## Estado producto (qué falta para venderlo a terceros)

- **Multi-tenant: hecho** para lo esencial (cuentas, aislamiento de decisiones y
  progreso). Falta: recuperación de contraseña, y que las lecciones finales
  dependientes del harness (idea validada) sean del dueño — hoy comparten los
  ficheros globales del dueño, así que un alumno "pasa" esa compuerta gratis.
- **Datos diferidos ~10-15 min** (la UI lo muestra): no anunciar "tiempo real"
  hasta resolverlo (ver storage / que cada alumno conecte su propio broker).
- **TLS**: la app habla HTTP; para internet usa el túnel Cloudflare (da https).
- El backend necesita el motor + DB vivos donde corra.

## Archivos

- `web/profesor_web.py` — servidor (starlette/uvicorn, sin deps nuevas) + auth
  multi-usuario (tabla `usuarios`, sesión firmada `uid.exp.firma`)
- `web/static/index.html` — la app (gráfico + pestañas En vivo / Tu idea / Escuela)
- `web/static/login.html` — acceso: alumno / crear cuenta / dueño
- `core/escuela.py`, `core/profesor_tiempo_real.py` — funciones aceptan
  `usuario_id` (por defecto 0 = dueño; el motor personal las llama sin cambio)
- `arrancar_profesor_web.bat` / `arrancar_profesor_web_red.bat`
