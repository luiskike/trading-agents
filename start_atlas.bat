@echo off
setlocal

set "ROOT=%~dp0"
set "VENV_PYTHONW=%ROOT%venv\Scripts\pythonw.exe"
set "VENV_PYTHON=%ROOT%venv\Scripts\python.exe"
set "RUNNER=%ROOT%core\atlas_runner.py"
set "PIDFILE=%ROOT%storage\atlas.pid"
set "LOGFILE=%ROOT%storage\atlas.log"

:: Crear carpeta storage si no existe
if not exist "%ROOT%storage" mkdir "%ROOT%storage"

:: Forzar UTF-8 para que Python maneje caracteres Unicode correctamente
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

:: Verificar si ATLAS ya está corriendo
if exist "%PIDFILE%" (
    set /p OLD_PID=<"%PIDFILE%"
    tasklist /FI "PID eq %OLD_PID%" 2>nul | find "%OLD_PID%" >nul
    if not errorlevel 1 (
        echo ATLAS ya está corriendo con PID %OLD_PID%.
        echo Ejecuta stop_atlas.bat primero si deseas reiniciarlo.
        pause
        exit /b 1
    )
    del "%PIDFILE%"
)

echo Iniciando ATLAS en segundo plano...
echo Logs en: %LOGFILE%
echo.

if exist "%VENV_PYTHONW%" (
    :: pythonw.exe: sin ventana de terminal visible
    start "" "%VENV_PYTHONW%" "%RUNNER%"
    echo ATLAS iniciado con pythonw (sin ventana visible).
) else (
    :: Fallback: python.exe en background, output al log
    start /B "" "%VENV_PYTHON%" "%RUNNER%" >> "%LOGFILE%" 2>&1
    echo ATLAS iniciado con python en background.
)

echo.
echo Para detener ATLAS ejecuta stop_atlas.bat
timeout /t 3 /nobreak >nul
endlocal
