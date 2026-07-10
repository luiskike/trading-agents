# Auto-login de IB Gateway con IBC (autonomía del alumno-máquina)

**Fecha:** 2026-07-08
**Problema que resuelve:** IB Gateway se quedaba sin sesión (puerto 4002 sin escuchar) →
el motor caía a yfinance permanentemente (470 errores "conexión rechazada" en un solo
día) → el carril autónomo (`broker.tipo=ib_paper`) NO colocaba órdenes paper. Sin
auto-login, cada caída de sesión requería re-login manual del Gateway.

**Solución:** [IBC](https://github.com/IbcAlpha/IBC) 3.24.1 instalado en `C:\IBC`.
IBC loguea el Gateway solo, acepta la conexión API en el puerto 4002 sin diálogos, y
lo reinicia cada día a la 01:00 **sin** re-login (mantiene la sesión viva).

## Lo ya configurado (hecho por Claude)

- **`C:\IBC\`** — IBC 3.24.1 descargado y extraído.
- **`C:\IBC\config.ini`** — ajustado para esta cuenta:
  - `TradingMode=paper`
  - `OverrideTwsApiPort=4002` (el puerto que espera `config.yaml → broker.puerto`)
  - `AcceptIncomingConnectionAction=accept` (sin diálogo al conectar el motor)
  - `ReadOnlyApi=no` (permite colocar órdenes)
  - `AutoRestartTime=01:00 AM` (reinicio diario sin re-login)
  - `ExistingSessionDetectedAction=primary`, `MinimizeMainWindow=yes`,
    `AcceptNonBrokerageAccountWarning=yes`, `ReloginAfterSecondFactorAuthenticationTimeout=yes`
- **`C:\IBC\StartGateway.bat`** — `TWS_MAJOR_VRSN=1047`, `TWS_PATH=C:\ibgateway`,
  `TWS_SETTINGS_PATH=C:\ibgateway`, `CONFIG=C:\IBC\config.ini`, `HIDE=yes`.
- **Tarea programada `IBC-Gateway-AutoStart`** — arranca `StartGateway.bat /INLINE` al
  iniciar sesión (delay 15s). Estado: *Ready*. Se activará en cuanto pegues credenciales.

## ✅ Resolución (2026-07-09) — fix del junction + credenciales

Al primer arranque IBC falló con **dos errores encadenados**, ambos por haber instalado la
versión **standalone "plana"** de Gateway 10.47 (deja los `jars` directamente en
`C:\ibgateway\jars`, sin la subcarpeta de versión que IBC espera):

- **ERRORLEVEL 1004** — `can't find jars folder`. IBC busca los jars en
  `%TWS_PATH%\ibgateway\%VER%\jars` (layout clásico), que no existía.
- **ERRORLEVEL 1007** — `Neither tws.vmoptions nor ibgateway.vmoptions could be found`.
  El primer intento de fix puso el junction en `C:\ibgateway\1047`, que **IBC interpreta como
  TWS** (busca `tws.vmoptions`). Para **Gateway** la ruta correcta es `C:\ibgateway\ibgateway\1047`
  (usa `ibgateway.vmoptions`).

**Fix aplicado** (idempotente, ver `fix_ibc_junction.bat` en la raíz del repo):

```bat
mkdir C:\ibgateway\ibgateway
mklink /J C:\ibgateway\ibgateway\1047 C:\ibgateway
```

Así `ibgateway\1047\{jars,.install4j,ibgateway.vmoptions,ibgateway.exe}` resuelven al install
plano. No requiere admin, no reinstala, conserva `jts.ini`/puerto/ApiOnly. **Si IB actualiza a
otra versión mayor**, recrear el junction con el nuevo número y ajustar `TWS_MAJOR_VRSN` en
`C:\IBC\StartGateway.bat` (línea ~34).

Con el junction + credenciales pegadas → **auto-login OK**: cuenta paper **DU1234567** logueada,
puerto 4002 LISTENING, y el motor conecta (`Broker 'ib_paper' conectado — precio y órdenes via
broker`). Nota: la cuenta paper usa **datos diferidos** (~10-15 min, sin suscripción de tiempo
real); activarla tiene coste y solo es gratis compartiendo desde una cuenta live fondeada.

## ⚠️ Paso manual pendiente (TÚ) — ya resuelto el 2026-07-09

1. Cierra el IB Gateway abierto manualmente (el que está sin login).
2. Edita **`C:\IBC\config.ini`** y reemplaza:
   - `IbLoginId=PEGA_AQUI_TU_USUARIO_IBKR` → tu usuario IBKR
   - `IbPassword=PEGA_AQUI_TU_PASSWORD` → tu contraseña IBKR
   > Es tu login **real** de IBKR (paper usa las mismas credenciales con `TradingMode=paper`).
   > El archivo queda en texto plano en `C:\IBC` — es una máquina de un solo usuario, pero
   > tenlo en cuenta. No está en el repo git.
3. Si tu cuenta tiene 2FA (IBKR Mobile), la **primera** vez tendrás que aprobar en el
   teléfono. Después, el auto-restart diario de las 01:00 mantiene la sesión sin re-login.

## Verificar que funciona

```powershell
# 1. Lanzar IBC a mano la primera vez (o cerrar/abrir sesión de Windows):
& "C:\IBC\StartGateway.bat" /INLINE

# 2. A los ~30-60s, el puerto 4002 debe escuchar:
(Test-NetConnection 127.0.0.1 -Port 4002 -WarningAction SilentlyContinue).TcpTestSucceeded
# → True
```

En `storage/atlas.log` deben desaparecer los `IBConnector.conectar: [WinError 1225]` y
aparecer la conexión IB OK. A partir de ahí el motor opera paper contra DU1234567.

## Notas

- El daily reset de IBKR (~23:45–00:45 ET del lado servidor) puede cerrar la sesión; el
  `AutoRestartTime=01:00 AM` la vuelve a levantar. Si IBKR fuerza re-auth completa (cada
  ~1 semana) puede requerir 2FA de nuevo — es límite de IBKR, no de IBC.
- Logs de IBC en `C:\IBC\Logs`.
- Relacionado: `docs/handoff_feed_ib.md` (reconexión del feed IB en el motor).
