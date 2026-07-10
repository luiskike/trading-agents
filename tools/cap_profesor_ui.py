"""Captura la ventana del Profesor ATLAS (o un panel suyo) para verificar la UI.

Por qué existe: capturar esta app customtkinter con PrintWindow desde OTRO proceso
(EnumWindows por título) es POCO fiable — CTk aplica la geometría real de la ventana
del SO con retraso y quedan ventanas "fantasma" de 160x28 que confunden la búsqueda.
El método FIABLE es hacerlo EN EL MISMO proceso: construir la app, bombear eventos, y
capturar por el HWND real que da root.wm_frame().

Uso:
    venv\\Scripts\\python.exe tools\\cap_profesor_ui.py salida.png [panel]
      panel (opcional): main (defecto) | ajustes | estado

Necesita PYTHONPATH al repo si se corre desde otra carpeta:
    set PYTHONPATH=C:\\trading-agents
Requiere pywin32 y Pillow (ya en el venv).
"""

import sys
import time
from ctypes import windll

import customtkinter as ctk
import win32gui
import win32ui
from PIL import Image


def _print_window(hwnd: int, out: str) -> tuple[int, int]:
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    hDC = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hDC)
    save = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc, w, h)
    save.SelectObject(bmp)
    windll.user32.PrintWindow(hwnd, save.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
    bi = bmp.GetInfo()
    Image.frombuffer(
        "RGB", (bi["bmWidth"], bi["bmHeight"]), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1
    ).save(out)
    win32gui.DeleteObject(bmp.GetHandle())
    save.DeleteDC()
    mfc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hDC)
    return w, h


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "profesor_ui.png"
    panel = sys.argv[2] if len(sys.argv) > 2 else "main"

    from ui.profesor_app import ProfesorApp

    ctk.set_appearance_mode("dark")
    root = ctk.CTk()
    app = ProfesorApp(root)
    for _ in range(8):
        root.update_idletasks()
        root.update()
        time.sleep(0.12)

    target_title = "Profesor ATLAS"
    if panel == "ajustes":
        app.on_ajustes()
        target_title = "Ajustes"
    elif panel == "estado":
        app.on_estado()
        target_title = "Estado del sistema"

    def cap():
        win = root
        if panel in ("ajustes", "estado"):
            for w in root.winfo_children():
                try:
                    if w.title() == target_title:
                        win = w
                except Exception:  # noqa: BLE001
                    pass
        win.lift()
        for _ in range(8):
            root.update_idletasks()
            root.update()
            time.sleep(0.1)
        hwnd = int(win.wm_frame(), 16)
        w, h = _print_window(hwnd, out)
        print("OK", out, w, h)
        root.quit()

    root.after(1200, cap)
    root.mainloop()
    root.destroy()


if __name__ == "__main__":
    main()
