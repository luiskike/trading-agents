@echo off
chcp 65001 >nul
title ATLAS - Profesor (app en paralelo)
cd /d C:\trading-agents

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore

call venv\Scripts\activate
python -m ui.profesor_app
