@echo off
chcp 65001 >nul
title ATLAS - Motor Trading NQ
color 0A
cd /d C:\trading-agents

powercfg /change standby-timeout-ac 0 >nul 2>&1

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set TF_CPP_MIN_LOG_LEVEL=3
set TF_ENABLE_ONEDNN_OPTS=0
set PYTHONWARNINGS=ignore

:: ── IB Gateway ───────────────────────────────────────────────────────────────
set IB_GW=C:\ibgateway\ibgateway.exe

tasklist /FI "IMAGENAME eq ibgateway.exe" 2>nul | find /I "ibgateway.exe" >nul
if %ERRORLEVEL% == 0 (
    echo  [IB Gateway] Ya esta corriendo. Continuando...
) else (
    if exist "%IB_GW%" (
        echo  [IB Gateway] Iniciando desde %IB_GW%...
        start "" "%IB_GW%"
        echo  [IB Gateway] Esperando 15 segundos para que cargue...
        timeout /t 15 /nobreak
    ) else (
        echo  [IB Gateway] AVISO: ejecutable no encontrado en %IB_GW%
        echo  [IB Gateway] Iniciando ATLAS sin IB Gateway...
    )
)

call venv\Scripts\activate

:: ── Watchdog ──────────────────────────────────────────────────────────────────
:: Arranca en ventana minimizada separada. Detecta congelamientos y reinicia ATLAS.
tasklist /FI "WINDOWTITLE eq ATLAS Watchdog" 2>nul | find /I "cmd.exe" >nul
if %ERRORLEVEL% == 0 (
    echo  [Watchdog] Ya esta corriendo.
) else (
    echo  [Watchdog] Iniciando guardian autonomo...
    start "ATLAS Watchdog" /MIN cmd /c "venv\Scripts\python.exe core\atlas_watchdog.py"
)

echo.
echo  [ATLAS] Iniciando motor...
echo  [ATLAS] Log: storage\atlas.log
echo  [ATLAS] Watchdog: storage\watchdog.log
echo  [ATLAS] Estado: storage\watchdog_status.txt
echo.

:loop
python core\atlas_launcher.py
echo.
echo  ATLAS se detuvo. Reiniciando en 10 segundos...
timeout /t 10 /nobreak
goto loop
