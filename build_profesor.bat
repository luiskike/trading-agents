@echo off
chcp 65001 >nul
title Build - Profesor ATLAS (.exe)
cd /d C:\trading-agents

:: Empaqueta la app del Profesor en dist\ProfesorATLAS\ProfesorATLAS.exe (onedir, sin consola).
:: El .exe lee los datos VIVOS del repo vía ATLAS_HOME (ver run_profesor.py).
:: Requiere el venv del proyecto. La salida (dist/, build/) está en .gitignore.

call venv\Scripts\activate
python -m pip install --quiet pyinstaller

python -m PyInstaller --noconfirm --windowed --name ProfesorATLAS --icon assets_icon.ico ^
  --collect-all customtkinter --collect-all CTkMessagebox --collect-all CTkToolTip ^
  --collect-all mplfinance --collect-all pywinstyles ^
  --hidden-import matplotlib.backends.backend_tkagg --hidden-import PIL._tkinter_finder ^
  --hidden-import core.escuela --hidden-import core.curriculo --hidden-import training.validar_idea ^
  --exclude-module tensorflow --exclude-module keras --exclude-module torch ^
  run_profesor.py

echo.
echo Listo. Ejecutable en: dist\ProfesorATLAS\ProfesorATLAS.exe
pause
