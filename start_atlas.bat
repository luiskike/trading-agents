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
echo [ATLAS] Verificando IB Gateway...
tasklist | findstr /i "ibgateway.exe" >nul 2>&1
if errorlevel 1 (
    start "" "C:\ibgateway\ibgateway.exe"
    timeout /t 15 /nobreak >nul
)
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
