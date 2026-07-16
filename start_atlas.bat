@echo off
chcp 65001 >nul
cd /d C:\trading-agents

:: Salir si ya hay una instancia de ATLAS corriendo — evita que Task Scheduler
:: o un doble clic maten el watchdog y el motor en ejecucion.
:: Chequeo por PID-file, NO wmic: wmic.exe se cuelga si el repositorio WMI se
:: atasca y congela el arranque PARA SIEMPRE, dejando el motor caido (paso el
:: 2026-07-14). atlas_runner escribe su PID en storage\atlas.pid; tasklist /FI
:: nunca se cuelga. El motor ademas se auto-protege con core\instance_guard.py.
setlocal enabledelayedexpansion
if exist "storage\atlas.pid" (
    set /p ATLAS_PID=<"storage\atlas.pid"
    tasklist /FI "PID eq !ATLAS_PID!" /FO CSV /NH 2>nul | findstr /i "python" >nul
    if not errorlevel 1 (
        echo [ATLAS] ATLAS ya esta en ejecucion ^(PID !ATLAS_PID!^). Saliendo para evitar duplicados.
        exit /b 0
    )
)
endlocal

echo [ATLAS] Matando procesos Python viejos...
taskkill /F /IM python.exe /T 2>nul
timeout /t 3 /nobreak >nul
echo [ATLAS] Verificando IB Gateway (puerto 4002)...
call :ensure_gateway
call :start_watchdog
echo [ATLAS] Iniciando motor...
:loop
venv\Scripts\python.exe core\atlas_launcher.py
echo ATLAS se detuvo. Reiniciando en 25 segundos...
timeout /t 25 /nobreak >nul
call :start_watchdog
goto loop

:start_watchdog
:: Sin wmic (se cuelga si WMI se atasca). Siempre intentamos arrancar el
:: watchdog; si ya hay uno, core\instance_guard.py hace que el nuevo se cierre
:: solo. Arrancar un python de mas es inofensivo; colgar el arranque no.
echo [ATLAS] Iniciando Watchdog...
start /min "" venv\Scripts\python.exe core\atlas_watchdog.py
exit /b

:ensure_gateway
:: IB Gateway lo arranca IBC como java.exe. NO existe C:\ibgateway\ibgateway.exe
:: (el .exe real es ibgateway1.exe); buscarlo por nombre fallaba SIEMPRE y lanzar
:: ese .exe fantasma colgaba el bat con un dialogo "archivo no encontrado" bajo
:: Task Scheduler (paso el 2026-07-15). Detectar por PUERTO 4002 y, si esta caido,
:: delegar el arranque CON auto-login a la tarea IBC-Gateway-AutoStart. Nunca
:: lanzar un .exe a mano.
netstat -an | findstr /c:":4002" | findstr /c:"LISTENING" >nul 2>&1
if not errorlevel 1 exit /b 0
echo [ATLAS] Gateway caido - arrancando IBC-Gateway-AutoStart...
schtasks /run /tn "IBC-Gateway-AutoStart" >nul 2>&1
for /l %%i in (1,1,20) do (
    timeout /t 2 /nobreak >nul
    netstat -an | findstr /c:":4002" | findstr /c:"LISTENING" >nul 2>&1
    if not errorlevel 1 exit /b 0
)
echo [ATLAS] AVISO: Gateway no levanto en ~40s; el motor ira en modo degradado (yfinance).
exit /b 0
