@echo off
setlocal

set "ROOT=%~dp0"
set "PIDFILE=%ROOT%storage\atlas.pid"
set "PYTHON=%ROOT%venv\Scripts\python.exe"
set "LAUNCHER=%ROOT%core\atlas_launcher.py"

:: Crear storage si no existe
if not exist "%ROOT%storage" mkdir "%ROOT%storage"

:: Evitar suspension de Windows
powercfg /change standby-timeout-ac 0 >nul 2>&1

:: Verificar si ya esta corriendo
if exist "%PIDFILE%" (
    set /p RUNNING_PID=<"%PIDFILE%"
    tasklist /FI "PID eq %RUNNING_PID%" 2>nul | find "%RUNNING_PID%" >nul
    if not errorlevel 1 (
        echo ATLAS ya esta corriendo (PID %RUNNING_PID%).
        echo Cierra la ventana de ATLAS o ejecuta stop_atlas.bat primero.
        timeout /t 4 /nobreak >nul
        exit /b 1
    )
    del "%PIDFILE%"
)

:: Crear script temporal para evitar problemas de comillas anidadas
set "TMPRUN=%TEMP%\atlas_run_%RANDOM%.bat"
(
    echo @echo off
    echo chcp 65001 ^>nul
    echo title ATLAS - Motor Trading NQ
    echo set PYTHONUTF8=1
    echo set PYTHONIOENCODING=utf-8
    echo set TF_CPP_MIN_LOG_LEVEL=3
    echo set TF_ENABLE_ONEDNN_OPTS=0
    echo set PYTHONWARNINGS=ignore
    echo cd /d "%ROOT%"
    echo "%PYTHON%" "%LAUNCHER%"
    echo echo.
    echo echo  Presiona cualquier tecla para cerrar esta ventana...
    echo pause ^>nul
) > "%TMPRUN%"

start "ATLAS - Motor Trading NQ" /HIGH cmd /k "%TMPRUN%"

echo.
echo  ATLAS iniciado. Busca la ventana "ATLAS - Motor Trading NQ".
echo  Para detener: ejecuta stop_atlas.bat o cierra esa ventana.
echo.
timeout /t 3 /nobreak >nul
endlocal
