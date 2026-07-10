@echo off
chcp 65001 >nul
:: ============================================================================
:: fix_ibc_junction.bat
:: ----------------------------------------------------------------------------
:: IBC espera el layout CLASICO de instalacion de IB Gateway:
::     %TWS_PATH%\ibgateway\%VERSION%\{jars,.install4j,ibgateway.vmoptions,ibgateway.exe}
:: Pero el instalador STANDALONE de Gateway 10.47 deja todo PLANO en:
::     C:\ibgateway\{jars,.install4j,ibgateway.vmoptions,ibgateway.exe}
:: Sin la subcarpeta de version, IBC falla con:
::   ERRORLEVEL 1004 -> "can't find jars folder"
::   ERRORLEVEL 1007 -> "Neither tws.vmoptions nor ibgateway.vmoptions could be found"
::
:: Fix: un directory junction en la ruta que IBC espera para GATEWAY, apuntando
:: al install plano. OJO A LA RUTA: para GATEWAY es  C:\ibgateway\ibgateway\%VER%
:: (NO  C:\ibgateway\%VER% , que IBC interpreta como TWS y busca tws.vmoptions).
::
:: Idempotente: no hace nada si el junction ya existe. No requiere admin.
:: Si IB actualiza a otra version mayor, cambia TWS_MAJOR_VRSN aqui Y en
:: C:\IBC\StartGateway.bat (linea ~34).
:: ============================================================================

set TWS_PATH=C:\ibgateway
set TWS_MAJOR_VRSN=1047
set LINK=%TWS_PATH%\ibgateway\%TWS_MAJOR_VRSN%

if not exist "%TWS_PATH%\jars" (
    echo [ERROR] No se encontro "%TWS_PATH%\jars". Revisa que IB Gateway este instalado en %TWS_PATH%.
    exit /b 1
)

if exist "%LINK%" (
    echo [OK] El junction ya existe: %LINK%
    exit /b 0
)

if not exist "%TWS_PATH%\ibgateway" mkdir "%TWS_PATH%\ibgateway"
mklink /J "%LINK%" "%TWS_PATH%"
if errorlevel 1 (
    echo [ERROR] No se pudo crear el junction.
    exit /b 1
)

:: Verificacion de las rutas que IBC realmente lee
if exist "%LINK%\jars\jts4launch-%TWS_MAJOR_VRSN%.jar" if exist "%LINK%\ibgateway.vmoptions" (
    echo [OK] Junction creado y verificado: %LINK% -^> %TWS_PATH%
    exit /b 0
)
echo [WARN] Junction creado pero faltan archivos esperados; revisa la version instalada.
exit /b 1
