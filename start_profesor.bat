@echo off
chcp 65001 >nul
title ATLAS - Profesor en vivo (push Telegram)
color 0A
cd /d C:\trading-agents

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore

call venv\Scripts\activate

:loop
python -m core.profesor_tiempo_real --loop --intervalo 15
echo.
echo  Profesor detenido. Reiniciando en 5 segundos...
timeout /t 5 /nobreak
echo.
goto loop
