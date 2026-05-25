@echo off
chcp 65001 >nul
title ATLAS - Dashboard
color 0B
cd /d C:\trading-agents

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore

call venv\Scripts\activate

:loop
python core\dashboard_launcher.py
echo.
echo  Dashboard detenido. Reiniciando en 5 segundos...
timeout /t 5 /nobreak
echo.
goto loop
