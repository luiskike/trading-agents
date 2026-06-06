@echo off
chcp 65001 >nul
cd /d C:\trading-agents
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
wmic process where "name='python.exe'" get commandline 2>nul | findstr /i "atlas_watchdog" >nul 2>&1
if errorlevel 1 (
    echo [ATLAS] Iniciando Watchdog...
    start /min "" venv\Scripts\python.exe core\atlas_watchdog.py
) else (
    echo [ATLAS] Watchdog ya en ejecucion - sin reinicio
)
exit /b
