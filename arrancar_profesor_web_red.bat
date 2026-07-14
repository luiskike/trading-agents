@echo off
rem Profesor ATLAS accesible desde tu red local (telefono, tablet, otro PC).
rem Requiere PROFESOR_WEB_CLAVE definida en .env — sin ella el servidor se niega.
rem La primera vez, permite el puerto en el firewall (como administrador):
rem   netsh advfirewall firewall add rule name="Profesor ATLAS web" dir=in action=allow protocol=TCP localport=8765
cd /d %~dp0
venv\Scripts\python.exe -X utf8 web\profesor_web.py --host 0.0.0.0 --port 8765
