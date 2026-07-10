"""Profesor ATLAS — app de escritorio en paralelo (ventana flotante "siempre encima").

Pensada para vivir al lado de TradingView: una ventana compacta que se actualiza sola
con el coaching en vivo, te deja evaluar tu propuesta (tesis+stop → fricciones) y revisar
tus decisiones (learning loop). Telegram queda como AGREGADO opcional (switch).

UI: customtkinter con estética de producto (superficies por capas con borde 1px, chips
de estado, un solo acento azul, tipografía jerárquica, sin emojis decorativos).
La lógica reutiliza ProfesorTiempoReal sin cambios; 4 pestañas:
  En vivo (coaching) · Evaluar (propuesta + valida mi idea) · Escuela · Visión
Lanzar: python -m ui.profesor_app   (o start_profesor_app.bat)
"""

import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

try:  # el gráfico es opcional: si matplotlib falla, la app sigue funcionando
    import matplotlib

    matplotlib.use("TkAgg")
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.figure import Figure

    _CHART_OK = True
except Exception:  # noqa: BLE001
    _CHART_OK = False

try:  # diálogos y tooltips temáticos (opcionales; fallback a nativos si faltan)
    from CTkMessagebox import CTkMessagebox
    from CTkToolTip import CTkToolTip

    _EXTRAS_OK = True
except Exception:  # noqa: BLE001
    _EXTRAS_OK = False

try:  # pulido de ventana Win11 (barra de título oscura, borde); opcional
    import pywinstyles

    _WINSTYLE_OK = True
except Exception:  # noqa: BLE001
    _WINSTYLE_OK = False

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.profesor_tiempo_real import ProfesorTiempoReal  # noqa: E402
from core.profesor_vision import ProfesorVision  # noqa: E402
from core.telegram_notifier import send_telegram  # noqa: E402

REFRESCO_MS = 15_000  # auto-refresh cada 15s
CAPTURAS_DIR = Path(r"C:\ATLAS-Knowledge\Profesor\capturas")  # capturas del modo manual
_ENV_FILE = (
    Path(os.environ.get("ATLAS_HOME") or Path(__file__).parent.parent) / ".env"
)  # config de keys (visión + Telegram)
_MARKER = Path.home() / ".profesor_atlas_seen"  # marca de primer arranque (onboarding)

# ── Paleta: dark slate por capas + un solo acento ──
BG = "#0a0d13"  # fondo de ventana
SURF = "#10141b"  # superficie (cards grandes)
CARD = "#151a23"  # elementos (botones, inputs)
HOVER = "#1d2430"
BORD = "#252c3a"  # borde 1px de todas las capas
FG = "#e2e6ee"
MUT = "#8a93a5"  # texto secundario
ACC = "#3b82f6"  # acento único (azul)
ACC_HOV = "#2f6fd6"
OK = "#34d07c"  # velas alcistas
DOWN = "#e5484d"  # velas bajistas
OK_BG = "#0f2a1c"
WARN = "#e3b341"
WARN_BG = "#2e2410"
CHIP_FG = "#a9b6cc"
CHIP_BG = "#1b2230"


def _idea_kwargs(v: dict) -> dict:
    """Convierte los valores del formulario 'Valida mi idea' en kwargs de
    parsear_idea (función pura, testeable). Campos vacíos → None (no filtra)."""

    def _f(s):
        s = str(s or "").strip().replace(",", ".")
        return float(s) if s else None

    def _i(s):
        s = str(s or "").strip()
        return int(s) if s else None

    lado = str(v.get("lado") or "")
    alin = str(v.get("alineado") or "")
    return {
        "lado": lado if lado in ("BUY", "SELL") else None,
        "dias": str(v.get("dias") or "").strip() or None,
        "alineado": True
        if alin.startswith("a favor")
        else (False if alin.startswith("en contra") else None),
        "rango_min": _f(v.get("rango_min")),
        "rango_max": _f(v.get("rango_max")),
        "vol_rel_min": _f(v.get("vol_rel_min")),
        "cruces_max": _i(v.get("cruces_max")),
        "setup": str(v.get("setup") or "orb"),
    }


class ProfesorApp:
    def __init__(self, root: ctk.CTk):
        self.prof = ProfesorTiempoReal()
        self.vision = ProfesorVision()
        self.root = root
        self._jobs = 0  # trabajos en segundo plano activos (barra de actividad)

        root.title("Profesor ATLAS")
        root.geometry("500x920")
        root.minsize(460, 700)
        root.configure(fg_color=BG)
        root.attributes("-topmost", True)

        # tipografía (jerarquía: marca 10 · precio 26 · secciones 10 · cuerpo 12)
        self.f_marca = ctk.CTkFont("Segoe UI", 10, "bold")
        self.f_precio = ctk.CTkFont("Segoe UI", 26, "bold")
        self.f_sec = ctk.CTkFont("Segoe UI", 10, "bold")
        self.f_chip = ctk.CTkFont("Segoe UI", 10, "bold")
        self.f_peq = ctk.CTkFont("Segoe UI", 11)
        self.f_btn = ctk.CTkFont("Segoe UI", 12)
        self.f_bold = ctk.CTkFont("Segoe UI", 12, "bold")
        self.f_mono = ctk.CTkFont("Consolas", 12)

        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=3)  # pestañas
        root.grid_rowconfigure(3, weight=2)  # respuestas

        # ── cabecera: marca + estado + precio + contexto + controles ──
        head = ctk.CTkFrame(
            root, fg_color=SURF, corner_radius=14, border_width=1, border_color=BORD
        )
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
        head.grid_columnconfigure(0, weight=1)

        fila_marca = ctk.CTkFrame(head, fg_color="transparent")
        fila_marca.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 0))
        fila_marca.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            fila_marca,
            text="A T L A S   ·   P R O F E S O R",
            text_color=MUT,
            font=self.f_marca,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.pill_estado = ctk.CTkLabel(
            fila_marca,
            text="  —  ",
            text_color=MUT,
            fg_color=CHIP_BG,
            corner_radius=99,
            font=self.f_chip,
            height=20,
        )
        self.pill_estado.grid(row=0, column=1, sticky="e")

        self.lbl_precio = ctk.CTkLabel(
            head, text="NQ  —", text_color=FG, font=self.f_precio, anchor="w"
        )
        self.lbl_precio.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 0))

        fila_ctx = ctk.CTkFrame(head, fg_color="transparent")
        fila_ctx.grid(row=2, column=0, sticky="ew", padx=14, pady=(2, 4))
        self.chip_regimen = ctk.CTkLabel(
            fila_ctx,
            text="  sin datos  ",
            text_color=CHIP_FG,
            fg_color=CHIP_BG,
            corner_radius=99,
            font=self.f_chip,
            height=20,
        )
        self.chip_regimen.pack(side="left")
        self.lbl_meta = ctk.CTkLabel(fila_ctx, text="", text_color=MUT, font=self.f_peq)
        self.lbl_meta.pack(side="left", padx=(10, 0))

        self.lbl_estado = ctk.CTkLabel(
            head, text="", text_color=WARN, font=self.f_peq, anchor="w", justify="left"
        )
        self.lbl_estado.grid(row=3, column=0, sticky="ew", padx=14)

        ctrl = ctk.CTkFrame(head, fg_color="transparent")
        ctrl.grid(row=4, column=0, sticky="ew", padx=10, pady=(2, 10))
        self.topmost = tk.BooleanVar(value=True)
        sw_top = ctk.CTkSwitch(
            ctrl,
            text="Encima",
            variable=self.topmost,
            command=self._toggle_top,
            font=self.f_peq,
            text_color=MUT,
            progress_color=ACC,
            switch_height=16,
            switch_width=34,
        )
        sw_top.pack(side="left", padx=(4, 12))
        self._tip(sw_top, "Mantiene la ventana sobre TradingView o tu bróker mientras operas.")
        self.tg_var = tk.BooleanVar(value=False)
        sw_tg = ctk.CTkSwitch(
            ctrl,
            text="Telegram",
            variable=self.tg_var,
            font=self.f_peq,
            text_color=MUT,
            progress_color=ACC,
            switch_height=16,
            switch_width=34,
        )
        sw_tg.pack(side="left")
        self._tip(sw_tg, "Envía además las respuestas del profesor a tu Telegram.")
        btn_act = ctk.CTkButton(
            ctrl,
            text="Actualizar",
            command=self.refrescar,
            width=84,
            height=28,
            font=self.f_peq,
            fg_color="transparent",
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=MUT,
        )
        btn_act.pack(side="right", padx=4)
        self._tip(btn_act, "Fuerza un refresco inmediato del contexto y el gráfico.")
        btn_cfg = ctk.CTkButton(
            ctrl,
            text="Ajustes",
            command=self.on_ajustes,
            width=72,
            height=28,
            font=self.f_peq,
            fg_color="transparent",
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=MUT,
        )
        btn_cfg.pack(side="right", padx=4)
        self._tip(btn_cfg, "Configura las API keys de visión y Telegram sin editar archivos.")
        btn_estado = ctk.CTkButton(
            ctrl,
            text="Estado",
            command=self.on_estado,
            width=64,
            height=28,
            font=self.f_peq,
            fg_color="transparent",
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=MUT,
        )
        btn_estado.pack(side="right", padx=4)
        self._tip(btn_estado, "Diagnóstico: qué está listo (motor, datos, visión, Telegram).")

        # ── pestañas ──
        self.tabs = ctk.CTkTabview(
            root,
            fg_color=SURF,
            border_width=1,
            border_color=BORD,
            segmented_button_fg_color=BG,
            segmented_button_selected_color=CARD,
            segmented_button_selected_hover_color=CARD,
            segmented_button_unselected_color=BG,
            segmented_button_unselected_hover_color=HOVER,
            text_color=FG,
            corner_radius=14,
        )
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=12, pady=6)
        tab_vivo = self.tabs.add("En vivo")
        tab_eval = self.tabs.add("Evaluar")
        tab_esc = self.tabs.add("Escuela")
        tab_vis = self.tabs.add("Visión")

        def _section(parent, texto):
            return ctk.CTkLabel(
                parent, text=texto.upper(), text_color=MUT, font=self.f_sec, anchor="w"
            )

        # En vivo — gráfico + coaching del momento
        tab_vivo.grid_columnconfigure(0, weight=1)
        tab_vivo.grid_rowconfigure(3, weight=1)  # el coaching crece; el gráfico es fijo
        _section(tab_vivo, "NQ · velas 1m con tu contexto (rango y precio)").grid(
            row=0, column=0, sticky="ew", padx=6, pady=(2, 4)
        )
        self._construir_grafico(tab_vivo)  # fila 1
        _section(tab_vivo, "Coaching del momento — se refresca cada 15 s").grid(
            row=2, column=0, sticky="ew", padx=6, pady=(6, 4)
        )
        self.txt = ctk.CTkTextbox(
            tab_vivo,
            fg_color=BG,
            text_color=FG,
            font=self.f_mono,
            wrap="word",
            corner_radius=10,
            border_width=1,
            border_color=BORD,
        )
        self.txt.grid(row=3, column=0, sticky="nsew", padx=2, pady=(0, 2))
        self.txt.configure(state="disabled")

        # Evaluar — propuesta + valida mi idea
        tab_eval.grid_columnconfigure(0, weight=1)
        _section(tab_eval, "Tu propuesta de trade").grid(
            row=0, column=0, sticky="ew", padx=6, pady=(2, 4)
        )
        fila1 = ctk.CTkFrame(tab_eval, fg_color="transparent")
        fila1.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.dir_var = tk.StringVar(value="BUY")
        ctk.CTkOptionMenu(
            fila1,
            variable=self.dir_var,
            values=["BUY", "SELL"],
            width=86,
            height=34,
            font=self.f_btn,
            fg_color=CARD,
            button_color=CARD,
            button_hover_color=HOVER,
            dropdown_fg_color=CARD,
            dropdown_hover_color=HOVER,
        ).pack(side="left")
        self.ent_stop = ctk.CTkEntry(
            fila1,
            width=110,
            height=34,
            placeholder_text="Stop",
            fg_color=BG,
            border_color=BORD,
            placeholder_text_color=MUT,
        )
        self.ent_stop.pack(side="left", padx=(8, 0))
        self.ent_obj = ctk.CTkEntry(
            fila1,
            width=110,
            height=34,
            placeholder_text="Objetivo",
            fg_color=BG,
            border_color=BORD,
            placeholder_text_color=MUT,
        )
        self.ent_obj.pack(side="left", padx=(8, 0))
        fila2 = ctk.CTkFrame(tab_eval, fg_color="transparent")
        fila2.grid(row=2, column=0, sticky="ew")
        fila2.grid_columnconfigure(0, weight=1)
        self.ent_tesis = ctk.CTkEntry(
            fila2,
            height=34,
            placeholder_text="Tu tesis en UNA frase — si no la puedes articular, no operes",
            fg_color=BG,
            border_color=BORD,
            placeholder_text_color=MUT,
        )
        self.ent_tesis.grid(row=0, column=0, sticky="ew")
        self.ent_tesis.bind("<Return>", lambda _e: self.on_eval())
        btn_eval = ctk.CTkButton(
            fila2,
            text="Evaluar",
            command=self.on_eval,
            width=92,
            height=34,
            font=self.f_bold,
            fg_color=ACC,
            hover_color=ACC_HOV,
        )
        btn_eval.grid(row=0, column=1, padx=(8, 0))
        self._tip(
            btn_eval,
            "Contrasta tu tesis con el contexto. No aprueba ni predice: señala fricciones "
            "para que TÚ decidas.",
        )
        ctk.CTkLabel(
            tab_eval,
            text="El profesor contrasta tu tesis con régimen, rango y tus fricciones.",
            text_color=MUT,
            font=self.f_peq,
            anchor="w",
        ).grid(row=3, column=0, sticky="ew", padx=6, pady=(4, 0))

        ctk.CTkFrame(tab_eval, fg_color=BORD, height=1).grid(
            row=4, column=0, sticky="ew", pady=12, padx=2
        )
        _section(tab_eval, "Laboratorio — ¿crees haber encontrado un edge?").grid(
            row=5, column=0, sticky="ew", padx=6, pady=(0, 4)
        )
        btn_valida = ctk.CTkButton(
            tab_eval,
            text="Valida mi idea   ·   harness honesto, 8 años",
            command=self.on_validar,
            height=42,
            anchor="w",
            font=self.f_bold,
            fg_color=CARD,
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=FG,
        )
        btn_valida.grid(row=6, column=0, sticky="ew", pady=(0, 4))
        self._tip(
            btn_valida,
            "Examina UNA idea contra 8 años con 3 compuertas honestas: train/test, "
            "p-valor y DSR. Acepta el veredicto.",
        )
        ctk.CTkLabel(
            tab_eval,
            text="3 compuertas: train/test, p-valor y DSR. Pre-declara UNA idea y acepta\n"
            "el veredicto — probar muchas y quedarte la que pasa infla los p-valores.",
            text_color=MUT,
            font=self.f_peq,
            anchor="w",
            justify="left",
        ).grid(row=7, column=0, sticky="ew", padx=6)

        # Escuela — mentoría y práctica deliberada
        tab_esc.grid_columnconfigure(0, weight=1)
        _section(tab_esc, "Mentoría y práctica deliberada").grid(
            row=0, column=0, sticky="ew", padx=6, pady=(2, 4)
        )

        def _item(parent, r, titulo, sub, cmd, primario=False):
            ctk.CTkButton(
                parent,
                text=titulo,
                command=cmd,
                height=40,
                anchor="w",
                font=self.f_bold if primario else self.f_btn,
                fg_color=ACC if primario else CARD,
                hover_color=ACC_HOV if primario else HOVER,
                border_width=0 if primario else 1,
                border_color=BORD,
                text_color="#ffffff" if primario else FG,
            ).grid(row=r, column=0, sticky="ew", pady=(6, 0))
            ctk.CTkLabel(parent, text=sub, text_color=MUT, font=self.f_peq, anchor="w").grid(
                row=r + 1, column=0, sticky="ew", padx=8
            )

        _item(
            tab_esc,
            1,
            "Modo enseñar — mi sesión de estudio",
            "Tu lección viva + lo que ATLAS aprendió desde tu última sesión.",
            self.on_escuela,
            primario=True,
        )
        _item(
            tab_esc,
            3,
            "Completar lección",
            "Las tareas se verifican contra la base de datos — no vale marcar leído.",
            self.on_escuela_completar,
        )
        _item(
            tab_esc,
            5,
            "Currículo — progreso por habilidad",
            "Mide habilidad, no PnL (últimos 30 días).",
            self.on_curriculo,
        )
        _item(
            tab_esc,
            7,
            "Reporte semanal — patrones de proceso",
            "Cuadrantes, fricciones recurrentes y foco de la semana.",
            self.on_reporte,
        )
        _item(
            tab_esc,
            9,
            "Revisar mis decisiones — learning loop",
            "Contrasta cada decisión con lo que hizo el mercado después.",
            self.on_revisar,
        )

        # Visión — el profesor lee tu gráfico
        tab_vis.grid_columnconfigure(0, weight=1)
        _section(tab_vis, "El profesor lee tu gráfico").grid(
            row=0, column=0, sticky="ew", padx=6, pady=(2, 4)
        )
        _item(
            tab_vis,
            1,
            "Analizar mi pantalla ahora",
            "Captura lo que ves y te enseña a leerlo (usa API key).",
            self.on_pantalla,
            primario=True,
        )
        _item(
            tab_vis,
            3,
            "Subir foto del gráfico",
            "Elige una captura guardada; sin API key pasa a modo manual.",
            self.on_foto,
        )
        _item(
            tab_vis,
            5,
            "Modo manual — tu cuenta Claude, sin coste de API",
            "Copia el prompt + captura y pégalos en claude.ai (gratis).",
            self.on_manual,
        )

        # ── área de respuestas ──
        barra = ctk.CTkFrame(root, fg_color="transparent")
        barra.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 0))
        barra.grid_columnconfigure(0, weight=1)
        _section(barra, "Respuestas del profesor").grid(row=0, column=0, sticky="w")
        self.progreso = ctk.CTkProgressBar(
            barra, mode="indeterminate", width=80, height=4, progress_color=ACC, fg_color=CARD
        )
        self.progreso.grid(row=0, column=1, padx=8)
        self.progreso.grid_remove()
        for col, (texto, cmd) in enumerate(
            [("Copiar", self._copiar_resp), ("Limpiar", self._limpiar_resp)], start=2
        ):
            ctk.CTkButton(
                barra,
                text=texto,
                command=cmd,
                width=60,
                height=24,
                font=self.f_peq,
                fg_color="transparent",
                hover_color=HOVER,
                border_width=1,
                border_color=BORD,
                text_color=MUT,
            ).grid(row=0, column=col, padx=(4, 0))

        self.resp = ctk.CTkTextbox(
            root,
            fg_color=SURF,
            text_color=FG,
            font=self.f_mono,
            wrap="word",
            corner_radius=14,
            border_width=1,
            border_color=BORD,
        )
        self.resp.grid(row=3, column=0, sticky="nsew", padx=12, pady=(4, 12))
        self.resp.configure(state="disabled")

        self._estilo_ventana(self.root)  # barra de título oscura (Win11)
        self.refrescar()
        self.root.after(700, self._primera_vez)  # onboarding: diagnóstico en el 1er arranque

    # ── helpers ──
    def _toggle_top(self):
        self.root.attributes("-topmost", self.topmost.get())

    def _estilo_ventana(self, win):
        """Pulido Win11: barra de título del color del fondo (sin costura) + borde sutil.
        Silencioso si pywinstyles no está o la versión de Windows no lo soporta.

        SIEMPRE diferido con after(): si se aplica antes de que la ventana esté realizada,
        pywinstyles fuerza un update() prematuro y deja un marco fantasma (160x28)."""
        if not _WINSTYLE_OK:
            return

        def _apply():
            for fn, arg in (
                (pywinstyles.change_header_color, BG),
                (pywinstyles.change_title_color, FG),
                (pywinstyles.change_border_color, BORD),
            ):
                try:
                    fn(win, arg)
                except Exception:  # noqa: BLE001, S110
                    pass

        try:
            win.after(150, _apply)
        except Exception:  # noqa: BLE001, S110
            pass

    def _dialogo(self, titulo, mensaje, icono="info", parent=None):
        """Diálogo temático (CTkMessagebox) con fallback a tkinter.messagebox nativo."""
        if _EXTRAS_OK:
            try:
                CTkMessagebox(
                    master=parent or self.root,
                    title=titulo,
                    message=mensaje,
                    icon=icono,
                    option_1="Entendido",
                    fg_color=SURF,
                    bg_color=SURF,
                    title_color=FG,
                    text_color=FG,
                    button_color=ACC,
                    button_text_color="#ffffff",
                    border_color=BORD,
                    border_width=1,
                    corner_radius=14,
                    font=self.f_btn,
                )
                return
            except Exception:  # noqa: BLE001  (si la API difiere, cae a nativo)
                pass
        {"warning": messagebox.showwarning, "cancel": messagebox.showerror}.get(
            icono, messagebox.showinfo
        )(titulo, mensaje)

    def _tip(self, widget, mensaje):
        """Añade un tooltip temático al widget (silencioso si la lib no está)."""
        if _EXTRAS_OK and widget is not None:
            try:
                CTkToolTip(
                    widget,
                    message=mensaje,
                    delay=0.35,
                    bg_color=CARD,
                    corner_radius=8,
                    border_width=1,
                    border_color=BORD,
                    font=self.f_peq,
                )
            except Exception:  # noqa: BLE001, S110
                pass

    def _set_text(self, widget, contenido):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", contenido)
        widget.configure(state="disabled")

    def _append_resp(self, contenido):
        stamp = time.strftime("%H:%M:%S")
        self.resp.configure(state="normal")
        self.resp.insert("1.0", f"─── {stamp} " + "─" * 30 + f"\n{contenido}\n\n")
        self.resp.configure(state="disabled")

    def _copiar_resp(self):
        texto = self.resp.get("1.0", "end").strip()
        if texto:
            self.root.clipboard_clear()
            self.root.clipboard_append(texto)

    def _limpiar_resp(self):
        self._set_text(self.resp, "")

    def _busy(self, delta: int):
        """Barra de actividad: visible mientras haya trabajos en segundo plano."""
        self._jobs = max(0, self._jobs + delta)
        if self._jobs:
            self.progreso.grid()
            self.progreso.start()
        else:
            self.progreso.stop()
            self.progreso.grid_remove()

    def _run_bg(self, aviso: str, trabajo, manual_fallback=None):
        """Anuncia `aviso`, ejecuta `trabajo` (callable → str) en un hilo para no
        congelar la UI y anexa el resultado en el hilo principal.

        Si `manual_fallback` se pasa y el resultado indica que el backend automático
        se quedó sin créditos/límite (visión), cae automáticamente al modo manual."""
        self._append_resp(aviso)
        self._busy(+1)

        def _hilo():
            try:
                txt = trabajo()
            except Exception as exc:
                txt = f"! {exc}"

            def _fin():
                self._busy(-1)
                if manual_fallback is not None and self.vision.es_sin_creditos(txt):
                    self._append_resp(
                        f"! {self.vision.sin_marcador(txt)} "
                        "→ cambiando a modo manual (tu cuenta Claude, gratis)."
                    )
                    manual_fallback()
                else:
                    self._append_resp(self.vision.sin_marcador(txt))

            self.root.after(0, _fin)

        threading.Thread(target=_hilo, daemon=True).start()

    def _contexto_vision(self) -> str:
        """Contexto que se le pasa a la visión: el estado vivo que calculan los agentes de
        ATLAS + la tesis del alumno. Así el profesor contrasta el gráfico con los mismos datos."""
        partes = []
        try:
            partes.append(self.prof.contexto_para_vision())
        except Exception:
            pass
        tesis = self.ent_tesis.get().strip()
        if tesis:
            partes.append(f"Lo que el alumno está pensando (su tesis): {tesis}")
        return "\n\n".join(partes)

    @staticmethod
    def _num(s):
        try:
            v = float(str(s).replace(",", "").strip())
            return v or None
        except Exception:
            return None

    # ── ajustes / configuración (API keys, sin editar .env a mano) ──
    @staticmethod
    def _env_dict() -> dict:
        """Lee las claves actuales de .env (para pre-rellenar el panel)."""
        d = {}
        try:
            for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    d[k.strip()] = v.strip().strip('"').strip("'")
        except Exception:  # noqa: BLE001
            pass
        return d

    @staticmethod
    def _escribir_env(cambios: dict) -> None:
        """Actualiza/añade claves en .env preservando el resto de líneas y comentarios."""
        try:
            lineas = _ENV_FILE.read_text(encoding="utf-8").splitlines()
        except Exception:  # noqa: BLE001
            lineas = []
        pendientes = dict(cambios)
        out = []
        for line in lineas:
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k = s.split("=", 1)[0].strip()
                if k in pendientes:
                    out.append(f"{k}={pendientes.pop(k)}")
                    continue
            out.append(line)
        out.extend(f"{k}={v}" for k, v in pendientes.items())
        _ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")

    def on_ajustes(self):
        """Panel para configurar las API keys de visión y Telegram sin editar archivos."""
        win = ctk.CTkToplevel(self.root)
        win.title("Ajustes")
        win.geometry("470x560")
        win.configure(fg_color=BG)
        win.attributes("-topmost", True)
        win.after(200, lambda: win.attributes("-topmost", True))
        self._estilo_ventana(win)
        win.grid_columnconfigure(0, weight=1)

        cur = self._env_dict()
        entries = {}
        fila = [0]

        def _seccion(texto):
            ctk.CTkLabel(win, text=texto.upper(), text_color=MUT, font=self.f_sec, anchor="w").grid(
                row=fila[0], column=0, sticky="ew", padx=16, pady=(14, 2)
            )
            fila[0] += 1

        def _campo(etiqueta, clave, pista, secreto=True):
            cont = ctk.CTkFrame(win, fg_color="transparent")
            cont.grid(row=fila[0], column=0, sticky="ew", padx=16, pady=(2, 2))
            cont.grid_columnconfigure(0, weight=1)
            fila[0] += 1
            ctk.CTkLabel(cont, text=etiqueta, text_color=FG, font=self.f_peq, anchor="w").grid(
                row=0, column=0, columnspan=2, sticky="w"
            )
            e = ctk.CTkEntry(
                cont,
                height=32,
                placeholder_text=pista,
                fg_color=SURF,
                border_color=BORD,
                placeholder_text_color=MUT,
                show="•" if secreto else "",
            )
            e.grid(row=1, column=0, sticky="ew", pady=(2, 0))
            if cur.get(clave):
                e.insert(0, cur[clave])
            entries[clave] = e
            if secreto:
                ver = tk.BooleanVar(value=False)
                ctk.CTkCheckBox(
                    cont,
                    text="ver",
                    variable=ver,
                    command=lambda cv=e, v=ver: cv.configure(show="" if v.get() else "•"),
                    width=44,
                    font=self.f_peq,
                    text_color=MUT,
                    fg_color=CARD,
                    hover_color=HOVER,
                    checkbox_width=16,
                    checkbox_height=16,
                    border_color=BORD,
                ).grid(row=1, column=1, padx=(8, 0))

        _seccion("Visión — análisis automático del gráfico")
        _campo("NVIDIA_API_KEY  ·  gratis (build.nvidia.com)", "NVIDIA_API_KEY", "pega tu key")
        _campo(
            "ANTHROPIC_API_KEY  ·  Claude, de pago (opcional)", "ANTHROPIC_API_KEY", "pega tu key"
        )
        _seccion("Telegram — alertas a tu móvil")
        _campo("TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "token del bot")
        _campo("TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_ID", "tu chat id", secreto=False)

        ctk.CTkLabel(
            win,
            text="Se guardan en .env (texto plano, en tu máquina). La visión se aplica al "
            "instante; Telegram, en el próximo envío.",
            text_color=MUT,
            font=self.f_peq,
            justify="left",
            anchor="w",
            wraplength=420,
        ).grid(row=fila[0], column=0, sticky="ew", padx=16, pady=(10, 4))
        fila[0] += 1

        def _guardar():
            cambios = {k: e.get().strip() for k, e in entries.items()}
            try:
                self._escribir_env(cambios)
            except Exception as exc:  # noqa: BLE001
                self._dialogo("Error", f"No pude escribir .env: {exc}", icono="cancel", parent=win)
                return
            import os

            for k in ("NVIDIA_API_KEY", "ANTHROPIC_API_KEY"):
                if cambios.get(k):
                    os.environ[k] = cambios[k]
            try:
                self.vision = ProfesorVision()  # aplica el backend de visión en caliente
            except Exception:  # noqa: BLE001
                pass
            win.destroy()
            self.refrescar()
            self._dialogo(
                "Guardado",
                "Ajustes guardados. La visión ya está activa si pegaste una key.",
                icono="check",
            )

        def _probar_tg():
            cambios = {k: e.get().strip() for k, e in entries.items()}
            try:
                self._escribir_env(
                    {k: cambios[k] for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}
                )
            except Exception:  # noqa: BLE001
                pass
            ok = send_telegram("Prueba de Profesor ATLAS — Telegram conectado.")
            self._dialogo(
                "Telegram",
                "Mensaje enviado — revisa tu Telegram."
                if ok
                else "No se pudo enviar. Revisa el token y el chat id.",
                icono="check" if ok else "warning",
                parent=win,
            )

        botones = ctk.CTkFrame(win, fg_color="transparent")
        botones.grid(row=fila[0], column=0, sticky="ew", padx=16, pady=(6, 14))
        botones.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            botones,
            text="Probar Telegram",
            command=_probar_tg,
            height=34,
            font=self.f_peq,
            fg_color="transparent",
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=MUT,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            botones,
            text="Guardar",
            command=_guardar,
            width=110,
            height=34,
            font=self.f_bold,
            fg_color=ACC,
            hover_color=ACC_HOV,
        ).grid(row=0, column=1, sticky="e")

    # ── diagnóstico de arranque / estado del sistema ──
    def _diagnostico(self) -> list:
        """Devuelve [(nombre, nivel, detalle, arreglo)] con nivel ok/warn/bad."""
        checks = []
        try:
            e = self.prof.estado()
            stale = e.get("stale_min", 9999)
            if stale < 5:
                checks.append(
                    ("Motor ATLAS", "ok", f"Activo — datos en vivo (NQ {e['precio']:,.2f})", "")
                )
            elif stale <= 90:
                checks.append(
                    (
                        "Motor ATLAS",
                        "warn",
                        f"Datos con {stale:.0f} min de antigüedad",
                        "Si el mercado está abierto, arranca el motor (start_atlas.bat).",
                    )
                )
            else:
                checks.append(
                    (
                        "Motor ATLAS",
                        "bad",
                        f"Sin datos recientes ({stale:.0f} min)",
                        "Arranca el motor: start_atlas.bat.",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            checks.append(
                (
                    "Motor ATLAS",
                    "bad",
                    f"No pude leer el estado ({exc})",
                    "Arranca el motor (start_atlas.bat) y revisa la base de datos.",
                )
            )
        try:
            from data.db import connect

            con = connect()
            cur = con.cursor()
            cur.execute("SELECT COUNT(*) FROM market_data")
            n = cur.fetchone()[0]
            con.close()
            checks.append(("Base de datos", "ok", f"Accesible — {n:,} velas guardadas", ""))
        except Exception as exc:  # noqa: BLE001
            checks.append(
                (
                    "Base de datos",
                    "bad",
                    f"No accesible ({exc})",
                    "Revisa que data/data.db exista y no esté bloqueada.",
                )
            )
        b = self.vision.backend
        if b == "openai":
            checks.append(("Visión del gráfico", "ok", "NVIDIA (gratis) activa", ""))
        elif b == "anthropic":
            checks.append(("Visión del gráfico", "ok", "Claude (de pago) activa", ""))
        else:
            checks.append(
                (
                    "Visión del gráfico",
                    "warn",
                    "No configurada (el Modo manual funciona igual, gratis)",
                    "Pega una NVIDIA_API_KEY en Ajustes para el análisis automático.",
                )
            )
        env = self._env_dict()
        if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
            checks.append(("Telegram", "ok", "Configurado (alertas al móvil)", ""))
        else:
            checks.append(
                (
                    "Telegram",
                    "warn",
                    "No configurado (opcional)",
                    "Añade token y chat id en Ajustes si quieres alertas al móvil.",
                )
            )
        return checks

    def on_estado(self):
        """Panel de diagnóstico: qué está listo para que el profesor funcione al 100%."""
        win = ctk.CTkToplevel(self.root)
        win.title("Estado del sistema")
        win.geometry("470x548")
        win.configure(fg_color=BG)
        win.attributes("-topmost", True)
        win.after(200, lambda: win.attributes("-topmost", True))
        self._estilo_ventana(win)
        win.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            win, text="ESTADO DEL SISTEMA", text_color=MUT, font=self.f_sec, anchor="w"
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 2))
        ctk.CTkLabel(
            win,
            text="Qué está listo para que el profesor funcione al 100%.",
            text_color=MUT,
            font=self.f_peq,
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 4))

        col = {
            "ok": (OK, OK_BG, "LISTO"),
            "warn": (WARN, WARN_BG, "REVISA"),
            "bad": (DOWN, "#2a1519", "FALTA"),
        }
        r = 2
        for nombre, nivel, detalle, arreglo in self._diagnostico():
            fg, bg, etiqueta = col[nivel]
            card = ctk.CTkFrame(
                win, fg_color=SURF, corner_radius=12, border_width=1, border_color=BORD
            )
            card.grid(row=r, column=0, sticky="ew", padx=14, pady=4)
            card.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                card,
                text=f"  {etiqueta}  ",
                text_color=fg,
                fg_color=bg,
                corner_radius=99,
                font=self.f_chip,
                height=20,
            ).grid(row=0, column=0, sticky="w", padx=(12, 8), pady=(10, 0))
            ctk.CTkLabel(card, text=nombre, text_color=FG, font=self.f_bold, anchor="w").grid(
                row=0, column=1, sticky="w", pady=(10, 0)
            )
            ctk.CTkLabel(
                card,
                text=detalle,
                text_color=MUT,
                font=self.f_peq,
                anchor="w",
                justify="left",
                wraplength=410,
            ).grid(row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(2, 0))
            if arreglo:
                ctk.CTkLabel(
                    card,
                    text="→ " + arreglo,
                    text_color=fg,
                    font=self.f_peq,
                    anchor="w",
                    justify="left",
                    wraplength=410,
                ).grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=(2, 10))
            else:
                ctk.CTkFrame(card, fg_color="transparent", height=8).grid(row=2, column=0)
            r += 1

        botones = ctk.CTkFrame(win, fg_color="transparent")
        botones.grid(row=r, column=0, sticky="ew", padx=16, pady=(10, 14))
        botones.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            botones,
            text="Abrir Ajustes",
            command=lambda: (win.destroy(), self.on_ajustes()),
            height=34,
            font=self.f_peq,
            fg_color="transparent",
            hover_color=HOVER,
            border_width=1,
            border_color=BORD,
            text_color=MUT,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            botones,
            text="Revisar de nuevo",
            command=lambda: (win.destroy(), self.on_estado()),
            width=140,
            height=34,
            font=self.f_bold,
            fg_color=ACC,
            hover_color=ACC_HOV,
        ).grid(row=0, column=1, sticky="e")

    def _primera_vez(self):
        """Auto-abre el diagnóstico solo la primera vez que se lanza la app (onboarding)."""
        try:
            if not _MARKER.exists():
                self.on_estado()
                _MARKER.write_text("seen", encoding="utf-8")
        except Exception:  # noqa: BLE001, S110
            pass

    # ── gráfico de velas embebido ──
    def _construir_grafico(self, parent):
        """Crea el lienzo matplotlib (velas 1m) embebido en la pestaña En vivo.
        Si matplotlib no está disponible, no hace nada y la app sigue igual."""
        self.fig = None
        if not _CHART_OK:
            ctk.CTkLabel(
                parent,
                text="(gráfico no disponible — falta matplotlib)",
                text_color=MUT,
                font=self.f_peq,
            ).grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))
            return
        self.fig = Figure(figsize=(4.6, 2.15), dpi=100)
        self.fig.patch.set_facecolor(BG)
        self.ax = self.fig.add_subplot(111)
        self.fig.subplots_adjust(left=0.115, right=0.995, top=0.98, bottom=0.06)
        self.canvas = FigureCanvasTkAgg(self.fig, master=parent)
        w = self.canvas.get_tk_widget()
        w.configure(bg=BG, highlightthickness=0)
        w.grid(row=1, column=0, sticky="ew", padx=2, pady=(0, 6))

    def _actualizar_grafico(self, rango=None, precio=None):
        """Redibuja las últimas ~90 velas de 1m con el rango (líneas punteadas) y el
        precio actual (línea de acento) superpuestos. Silencioso ante cualquier error."""
        if not _CHART_OK or self.fig is None:
            return
        try:
            from data.db import connect

            con = connect()
            cur = con.cursor()
            cur.execute(
                "SELECT open,high,low,close FROM market_data WHERE interval='1m' "
                "ORDER BY timestamp DESC LIMIT 90"
            )
            rows = cur.fetchall()[::-1]
            con.close()
            if not rows:
                return
            ax = self.ax
            ax.clear()
            ax.set_facecolor(BG)
            for i, (o, h, low, c) in enumerate(rows):
                col = OK if c >= o else DOWN
                ax.plot([i, i], [low, h], color=col, linewidth=0.8, solid_capstyle="round")
                ax.plot([i, i], [o, c], color=col, linewidth=2.4, solid_capstyle="round")
            n = len(rows)
            if rango:
                lo, hi = rango
                for y in (lo, hi):
                    ax.axhline(y, color=MUT, linewidth=0.7, linestyle=(0, (4, 3)), alpha=0.65)
            if precio:
                ax.axhline(precio, color=ACC, linewidth=0.9, alpha=0.95)
            ax.set_xlim(-1, n)
            ax.margins(y=0.08)
            for s in ax.spines.values():
                s.set_color(BORD)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
            ax.tick_params(colors=MUT, labelsize=7, length=0)
            ax.set_xticks([])
            ax.grid(True, axis="y", color=BORD, linewidth=0.4, alpha=0.4)
            self.canvas.draw_idle()
        except Exception:  # noqa: BLE001, S110
            pass

    # ── ciclo de refresco ──
    def refrescar(self):
        try:
            e = self.prof.estado()
            reg = e["agentes"].get("RegimeAgent", {}).get("data", {}).get("regimen", "?")
            lo, hi = e["rango"]
            self.lbl_precio.configure(text=f"NQ  {e['precio']:,.2f}")
            self.chip_regimen.configure(text=f"  {str(reg).replace('_', ' ').lower()}  ")
            self.lbl_meta.configure(text=f"rango {lo:,.0f}–{hi:,.0f}   ·   ops hoy {e['ops_hoy']}")
            if e["stale_min"] > 5:
                self.pill_estado.configure(
                    text=f"  ● DATOS {e['stale_min']:.0f} MIN  ", text_color=WARN, fg_color=WARN_BG
                )
                self.lbl_estado.configure(
                    text="Mercado en pausa o feed apagado — enciende ATLAS+IB para tiempo real.",
                    text_color=MUT,
                )
            else:
                self.pill_estado.configure(text="  ● EN VIVO  ", text_color=OK, fg_color=OK_BG)
                self.lbl_estado.configure(text="")
            self._set_text(self.txt, self.prof.coaching_actual(html=False))
            self._actualizar_grafico(e["rango"], e["precio"])
        except Exception as exc:
            self.pill_estado.configure(text="  ● SIN DATOS  ", text_color=WARN, fg_color=WARN_BG)
            self._set_text(
                self.txt,
                f"Error leyendo estado: {exc}\n\n"
                "¿Está ATLAS corriendo y la base de datos accesible?",
            )
        self.root.after(REFRESCO_MS, self.refrescar)

    def on_eval(self):
        tesis = self.ent_tesis.get().strip()
        if not tesis:
            self._dialogo(
                "Falta tesis",
                "Escribe tu tesis en una frase. Si no la puedes articular, no operes.",
                icono="warning",
            )
            return
        txt = self.prof.evaluar_propuesta(
            self.dir_var.get(),
            tesis,
            invalidacion=self._num(self.ent_stop.get()),
            objetivo=self._num(self.ent_obj.get()),
        )
        self._append_resp(txt)
        if self.tg_var.get():
            send_telegram(txt)

    def on_foto(self):
        ruta = filedialog.askopenfilename(
            title="Elige una captura del gráfico",
            filetypes=[("Imágenes", "*.png *.jpg *.jpeg *.gif *.webp")],
        )
        if not ruta:
            return
        # Sin API key → modo manual con esa imagen (usa tu cuenta Claude, gratis).
        if not self.vision.disponible:
            self._entregar_manual(Path(ruta))
            return
        ctx = self._contexto_vision()  # estado vivo de ATLAS + tesis del alumno
        enviar_tg = self.tg_var.get()

        def _trabajo():
            txt = self.vision.analizar_grafico(ruta, ctx)
            if enviar_tg and not self.vision.es_sin_creditos(txt):
                send_telegram(txt)
            return txt

        self._run_bg(
            f"Analizando {Path(ruta).name}… (puede tardar unos segundos)",
            _trabajo,
            manual_fallback=lambda: self._entregar_manual(Path(ruta)),
        )

    def on_pantalla(self):
        """Captura la pantalla completa y se la pasa al profesor para que enseñe a leerla.
        Oculta esta ventana antes de capturar para no salir en la foto."""
        if not self.vision.disponible:
            self._dialogo(
                "Falta API key",
                "El análisis automático necesita una key en .env:\n"
                "  • NVIDIA_API_KEY  → GRATIS (build.nvidia.com), o\n"
                "  • ANTHROPIC_API_KEY  → visión de Claude (mejor, cuesta por uso).\n\n"
                "Si no tienes ninguna, usa «Modo manual»: hace lo mismo gratis con tu "
                "cuenta de Claude (copiar/pegar en claude.ai).",
                icono="info",
            )
            return
        ctx = self._contexto_vision()  # estado vivo de ATLAS + tesis del alumno
        self.root.withdraw()  # ocúltate para no aparecer en la captura
        # da ~150ms a que el sistema borre la ventana antes de capturar
        self.root.after(150, lambda: self._capturar_y_analizar(ctx))

    def _capturar_y_analizar(self, ctx):
        try:
            img_bytes = self.vision.capturar_pantalla()
        except Exception as exc:
            self.root.deiconify()
            self._append_resp(f"! No se pudo capturar la pantalla: {exc}")
            return
        self.root.deiconify()  # vuelve a mostrar la ventana ya capturada
        enviar_tg = self.tg_var.get()

        def _trabajo():
            txt = self.vision.analizar_imagen_bytes(img_bytes, ctx)
            if enviar_tg and not self.vision.es_sin_creditos(txt):
                send_telegram(txt)
            return txt

        def _manual():
            # sin créditos → guardamos la captura ya tomada y entregamos modo manual
            try:
                ruta = self.vision.guardar_png(img_bytes, CAPTURAS_DIR)
            except Exception as exc:
                self._append_resp(f"! No se pudo guardar la captura para modo manual: {exc}")
                return
            self._entregar_manual(ruta)

        self._run_bg(
            "Analizando tu pantalla… (puede tardar unos segundos)",
            _trabajo,
            manual_fallback=_manual,
        )

    def on_manual(self):
        """Modo GRATIS: captura la pantalla, genera el prompt (reglas + contexto vivo) y lo
        deja en el portapapeles para que lo pegues en claude.ai con tu suscripción y adjuntes
        la captura. No usa la API de pago ni necesita ANTHROPIC_API_KEY."""
        self._append_resp("Preparando modo manual (tu cuenta Claude)…")
        self.root.withdraw()  # ocúltate para no salir en la captura
        self.root.after(150, self._preparar_manual)

    def _preparar_manual(self):
        try:
            img_bytes = self.vision.capturar_pantalla()
        except Exception as exc:
            self.root.deiconify()
            self._append_resp(
                f"! No se pudo capturar la pantalla: {exc}\n"
                "(El modo manual necesita Pillow: pip install pillow.)"
            )
            return
        self.root.deiconify()
        try:
            ruta = self.vision.guardar_png(img_bytes, CAPTURAS_DIR)
        except Exception as exc:
            self._append_resp(f"! No se pudo guardar la captura: {exc}")
            return
        self._entregar_manual(ruta)

    def _entregar_manual(self, ruta: Path):
        """Genera el prompt (reglas + contexto vivo + tesis), lo copia al portapapeles, abre
        claude.ai y la carpeta de la imagen, y muestra las instrucciones. Compartido por la
        captura de pantalla y por subir una foto sin API key. No usa la API de pago."""
        import os
        import webbrowser

        prompt = self.vision.prompt_manual(self._contexto_vision())
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update()  # fuerza a que el portapapeles persista al cerrar
            copiado = "Prompt copiado al portapapeles (Ctrl+V para pegarlo)."
        except Exception:
            copiado = "No pude copiar al portapapeles — copia el prompt del texto de abajo."
        try:
            os.startfile(ruta.parent)  # abre la carpeta para arrastrar la imagen  # noqa: S606
        except Exception:
            pass
        try:
            webbrowser.open("https://claude.ai/new")
        except Exception:
            pass

        self._append_resp(
            "MODO MANUAL — usa tu cuenta Claude (sin coste de API):\n"
            f"{copiado}\n"
            f"Imagen:\n   {ruta}\n\n"
            "Pasos:\n"
            "1. En la pestaña de claude.ai que abrí, PEGA (Ctrl+V) el prompt en el chat.\n"
            "2. Adjunta la imagen: arrástrala desde la carpeta que abrí (o usa el clip).\n"
            "3. Envía. Claude te enseñará a leer el gráfico con tu suscripción.\n\n"
            "── Prompt (por si el portapapeles se sobrescribe) ──\n"
            f"{prompt}"
        )

    def on_revisar(self):
        revs = self.prof.revisar_decisiones()
        if not revs:
            self._append_resp(
                "Nada listo para revisar todavía (las decisiones necesitan mercado posterior)."
            )
            return
        for r in revs:
            self._append_resp(r)
            if self.tg_var.get():
                send_telegram(r)

    def on_reporte(self):
        """Reporte de práctica deliberada: agrega tus decisiones y te muestra tus patrones de
        proceso (cuadrantes, fricciones recurrentes, foco de la semana)."""
        enviar_tg = self.tg_var.get()

        def _trabajo():
            txt = self.prof.reporte_semanal(dias=7, html=False)
            if enviar_tg:
                send_telegram(self.prof.reporte_semanal(dias=7, html=True))
            return txt

        self._run_bg("Generando reporte de práctica deliberada…", _trabajo)

    def on_curriculo(self):
        """Currículo: progreso por habilidad (no por PnL)."""
        enviar_tg = self.tg_var.get()

        def _trabajo():
            txt = self.prof.reporte_curriculo(dias=30, html=False)
            if enviar_tg:
                send_telegram(self.prof.reporte_curriculo(dias=30, html=True))
            return txt

        self._run_bg("Generando currículo (progreso por habilidad)…", _trabajo)

    def on_validar(self):
        """Formulario 'Valida mi idea' (Fase C): expresa una intuición como filtro
        sobre un setup y el harness la examina con las 3 compuertas honestas."""
        win = ctk.CTkToplevel(self.root)
        win.title("Valida mi idea")
        win.configure(fg_color=BG)
        win.attributes("-topmost", True)
        # CTkToplevel a veces pierde el topmost al renderizar — reafírmalo
        win.after(200, lambda: win.attributes("-topmost", True))
        self._estilo_ventana(win)
        win.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            win,
            text="VALIDA MI IDEA — HARNESS HONESTO",
            text_color=MUT,
            font=self.f_sec,
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(12, 6))

        campos = {}
        fila = [1]

        def _fila(etiqueta, widget):
            r = fila[0]
            ctk.CTkLabel(win, text=etiqueta, text_color=FG, font=self.f_peq, anchor="w").grid(
                row=r, column=0, sticky="w", padx=(14, 8), pady=4
            )
            widget.grid(row=r, column=1, sticky="ew", padx=(0, 14), pady=4)
            fila[0] += 1

        def _entry(placeholder=""):
            return ctk.CTkEntry(
                win,
                height=32,
                placeholder_text=placeholder,
                fg_color=SURF,
                border_color=BORD,
                placeholder_text_color=MUT,
            )

        def _menu(var, valores):
            return ctk.CTkOptionMenu(
                win,
                variable=var,
                values=valores,
                height=32,
                font=self.f_peq,
                fg_color=CARD,
                button_color=CARD,
                button_hover_color=HOVER,
                dropdown_fg_color=CARD,
                dropdown_hover_color=HOVER,
            )

        campos["nombre"] = _entry("p. ej. ORB solo jueves con volumen")
        _fila("Nombre de tu idea *", campos["nombre"])
        campos["setup"] = tk.StringVar(value="orb")
        _fila("Setup (pool de candidatos)", _menu(campos["setup"], ["orb", "vwap", "momentum"]))
        campos["lado"] = tk.StringVar(value="ambos")
        _fila("Lado", _menu(campos["lado"], ["ambos", "BUY", "SELL"]))
        campos["dias"] = _entry("jue,vie — vacío = todos")
        _fila("Días", campos["dias"])
        campos["alineado"] = tk.StringVar(value="indiferente")
        _fila(
            "Dirección interna / pendiente",
            _menu(campos["alineado"], ["indiferente", "a favor", "en contra"]),
        )
        for clave, etiq, pista in [
            ("rango_min", "Magnitud mínima (pts)", "vacío = sin filtro"),
            ("rango_max", "Magnitud máxima (pts)", "vacío = sin filtro"),
            ("vol_rel_min", "Vol. relativo 1ª hora ≥", "solo orb"),
            ("cruces_max", "Cruces VWAP ≤", "solo vwap"),
        ]:
            campos[clave] = _entry(pista)
            _fila(etiq, campos[clave])

        ctk.CTkLabel(
            win,
            text="Pre-declara UNA idea y acepta el veredicto. Probar muchas y quedarte\n"
            "la que pasa infla los p-valores (data snooping). La primera vez por\n"
            "setup tarda ~1-2 min (simula 8 años).",
            text_color=WARN,
            font=self.f_peq,
            justify="left",
            anchor="w",
        ).grid(row=fila[0], column=0, columnspan=2, sticky="w", padx=14, pady=(10, 2))
        fila[0] += 1

        def _examinar():
            nombre = campos["nombre"].get().strip()
            if not nombre:
                self._dialogo(
                    "Falta nombre", "Ponle nombre a tu idea.", icono="warning", parent=win
                )
                return
            valores = {
                k: (v.get() if hasattr(v, "get") else v) for k, v in campos.items() if k != "nombre"
            }
            try:
                kwargs = _idea_kwargs(valores)
            except ValueError as exc:
                self._dialogo("Formulario", f"Valor no válido: {exc}", icono="cancel", parent=win)
                return
            win.destroy()

            def _trabajo():
                from training.validar_idea import guardar, parsear_idea, render, validar

                spec = parsear_idea(nombre, **kwargs)
                res = validar(spec)
                txt = render(res)
                guardar(res)
                return txt

            self._run_bg(f"Examinando «{nombre}» contra 8 años (puede tardar)…", _trabajo)

        ctk.CTkButton(
            win,
            text="Examinar con el harness",
            command=_examinar,
            height=38,
            font=self.f_bold,
            fg_color=ACC,
            hover_color=ACC_HOV,
        ).grid(row=fila[0], column=0, columnspan=2, sticky="ew", padx=14, pady=(8, 14))

    def on_escuela(self):
        """MODO ENSEÑAR: sesión de estudio — lo que ATLAS aprendió + tu lección viva."""

        def _trabajo():
            from core import escuela

            return escuela.sesion_estudio()

        self._run_bg("Preparando tu sesión de estudio…", _trabajo)

    def on_escuela_completar(self):
        """Intenta completar la lección actual (las de tarea se verifican con datos)."""

        def _trabajo():
            from core import escuela

            _ok, txt = escuela.completar()
            return txt

        self._run_bg("Verificando tu lección…", _trabajo)


def main():
    ctk.set_appearance_mode("dark")
    root = ctk.CTk()
    ProfesorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
