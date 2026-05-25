@echo off
setlocal

set "ROOT=%~dp0"
set "PIDFILE=%ROOT%storage\atlas.pid"
set "LOGFILE=%ROOT%storage\atlas.log"

echo Deteniendo ATLAS...

if not exist "%PIDFILE%" (
    echo No se encontro atlas.pid — ATLAS puede no estar corriendo.
    goto :buscar_por_nombre
)

set /p SAVED_PID=<"%PIDFILE%"
echo Proceso PID: %SAVED_PID%

tasklist /FI "PID eq %SAVED_PID%" 2>nul | find "%SAVED_PID%" >nul
if errorlevel 1 (
    echo El proceso ya no estaba corriendo.
    del "%PIDFILE%"
    goto :buscar_por_nombre
)

taskkill /PID %SAVED_PID% /F >nul 2>&1
if not errorlevel 1 (
    echo ATLAS detenido correctamente (PID %SAVED_PID%).
    echo [%DATE% %TIME%] ATLAS detenido manualmente (PID %SAVED_PID%). >> "%LOGFILE%"
) else (
    echo No se pudo detener el proceso %SAVED_PID%.
)
del "%PIDFILE%" 2>nul
goto :fin

:buscar_por_nombre
:: Buscar atlas_runner entre todos los procesos python/pythonw via WMIC
echo Buscando atlas_runner.py por nombre de proceso...
set "ENCONTRADO=0"

for /f "skip=1 tokens=1" %%P in ('wmic process where "name='pythonw.exe'" get ProcessId 2^>nul') do (
    if not "%%P"=="" (
        wmic process where "ProcessId=%%P" get CommandLine 2>nul | find "atlas_runner" >nul
        if not errorlevel 1 (
            taskkill /PID %%P /F >nul 2>&1
            echo ATLAS detenido (pythonw PID %%P).
            echo [%DATE% %TIME%] ATLAS detenido (pythonw PID %%P). >> "%LOGFILE%"
            set "ENCONTRADO=1"
        )
    )
)

for /f "skip=1 tokens=1" %%P in ('wmic process where "name='python.exe'" get ProcessId 2^>nul') do (
    if not "%%P"=="" (
        wmic process where "ProcessId=%%P" get CommandLine 2>nul | find "atlas_runner" >nul
        if not errorlevel 1 (
            taskkill /PID %%P /F >nul 2>&1
            echo ATLAS detenido (python PID %%P).
            echo [%DATE% %TIME%] ATLAS detenido (python PID %%P). >> "%LOGFILE%"
            set "ENCONTRADO=1"
        )
    )
)

if "%ENCONTRADO%"=="0" (
    echo No se encontro ningun proceso de ATLAS corriendo.
)

:fin
echo Listo.
timeout /t 2 /nobreak >nul
endlocal
