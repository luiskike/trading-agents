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

## Estado producto (qué falta para venderlo a terceros)

- Es single-tenant: una clave, un alumno, lee la trading.db local. Multi-usuario
  = separar decisiones/progreso por usuario (columna usuario_id) + registro.
- Datos diferidos ~10-15 min (la UI lo muestra — no anunciarlo como "tiempo
  real" hasta resolver [datos en tiempo real](../storage/) / broker propio del usuario).
- El backend necesita el motor + DB vivos en esta máquina (o donde corran).

## Archivos

- `web/profesor_web.py` — servidor (starlette/uvicorn, sin deps nuevas) + auth
- `web/static/index.html` — la app (gráfico + pestañas En vivo / Tu idea / Escuela)
- `web/static/login.html` — página de acceso
- `arrancar_profesor_web.bat` / `arrancar_profesor_web_red.bat`
