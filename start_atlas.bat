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

call venv\Scripts\activate

:loop
python core\atlas_launcher.py
echo.
echo  ATLAS se detuvo. Reiniciando en 10 segundos...
timeout /t 10 /nobreak
goto loop
