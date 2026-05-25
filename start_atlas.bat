@echo off
setlocal enabledelayedexpansion

:: Modo interno: loop de auto-restart (corre dentro de la ventana nueva)
if "%~1"=="--loop" goto :run_loop

:: ==============================================================================
:: MODO INICIO - doble clic desde el Explorador de Windows
:: ==============================================================================

set "ROOT=%~dp0"
set "PIDFILE=%ROOT%storage\atlas.pid"

:: Crear carpeta storage si no existe
if not exist "%ROOT%storage" mkdir "%ROOT%storage"

:: Evitar que Windows suspenda el equipo mientras ATLAS corre (AC power)
powercfg /change standby-timeout-ac 0 >nul 2>&1

:: Verificar si ATLAS ya esta corriendo
if exist "%PIDFILE%" (
    set /p OLD_PID=<"%PIDFILE%"
    tasklist /FI "PID eq !OLD_PID!" 2>nul | find "!OLD_PID!" >nul
    if not errorlevel 1 (
        echo ATLAS ya esta corriendo con PID !OLD_PID!.
        echo Ejecuta stop_atlas.bat primero si deseas reiniciarlo.
        pause
        exit /b 1
    )
    del "%PIDFILE%"
)

:: Abrir ventana visible con titulo, prioridad alta y loop de auto-restart
start "ATLAS - Motor Trading NQ" /HIGH cmd /k ^
    "set PYTHONUTF8=1 && set PYTHONIOENCODING=utf-8 && cd /d "%~dp0" && "%~f0" --loop"

echo.
echo ATLAS iniciado en ventana separada (prioridad ALTA).
echo Ventana: "ATLAS - Motor Trading NQ"
echo Para detener: ejecuta stop_atlas.bat o cierra esa ventana.
echo.
timeout /t 3 /nobreak >nul
exit /b 0


:: ==============================================================================
:: LOOP DE AUTO-RESTART - corre dentro de la ventana nueva
:: ==============================================================================
:run_loop
set "ROOT=%~dp0"
set "VENV_PYTHON=%ROOT%venv\Scripts\python.exe"
set "RUNNER=%ROOT%core\atlas_runner.py"

title ATLAS - Motor Trading NQ
color 0A

echo ================================================================
echo   ATLAS - Motor de Trading Autonomo NQ
echo   Auto-restart activo. Cierra esta ventana para detener.
echo ================================================================
echo.

:loop
echo [%DATE% %TIME%] Iniciando ATLAS...
echo ----------------------------------------------------------------

"%VENV_PYTHON%" "%RUNNER%"

:: Si llega aqui: el proceso termino por crash o Ctrl+C
echo.
echo [%DATE% %TIME%] ATLAS se detuvo. Reiniciando en 10 segundos...
echo Presiona Ctrl+C para cancelar el reinicio.
echo ----------------------------------------------------------------

timeout /t 10 /nobreak

:: Limpiar PID file huerfano si quedo
if exist "%ROOT%storage\atlas.pid" del "%ROOT%storage\atlas.pid" >nul 2>&1

goto loop
