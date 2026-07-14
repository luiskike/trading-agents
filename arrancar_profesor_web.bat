@echo off
rem Profesor ATLAS en el navegador (Hito 1) — http://127.0.0.1:8765
cd /d %~dp0
start "" http://127.0.0.1:8765
venv\Scripts\python.exe -X utf8 web\profesor_web.py --port 8765
