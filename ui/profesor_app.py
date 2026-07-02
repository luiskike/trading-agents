"""Profesor ATLAS — app de escritorio en paralelo (ventana flotante "siempre encima").

Pensada para vivir al lado de TradingView: una ventana compacta que se actualiza sola
con el coaching en vivo, te deja evaluar tu propuesta (tesis+stop → fricciones) y revisar
tus decisiones (learning loop). Telegram queda como AGREGADO opcional (checkbox).

Stdlib pura (tkinter) — sin dependencias nuevas. Reutiliza ProfesorTiempoReal.
Lanzar: python -m ui.profesor_app   (o start_profesor_app.bat)
"""

import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.profesor_tiempo_real import ProfesorTiempoReal  # noqa: E402
from core.profesor_vision import ProfesorVision  # noqa: E402
from core.telegram_notifier import send_telegram  # noqa: E402

REFRESCO_MS = 15_000  # auto-refresh cada 15s
CAPTURAS_DIR = Path(r"C:\ATLAS-Knowledge\Profesor\capturas")  # capturas del modo manual
BG = "#0e1117"
FG = "#e6e6e6"
ACC = "#4da3ff"
WARN = "#ffb454"
OK = "#3fb950"


class ProfesorApp:
    def __init__(self, root: tk.Tk):
        self.prof = ProfesorTiempoReal()
        self.vision = ProfesorVision()
        self.root = root
        root.title("🎓 Profesor ATLAS")
        root.geometry("460x720")
        root.configure(bg=BG)
        root.attributes("-topmost", True)

        # ── barra superior: métricas + controles ──
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=10, pady=(8, 4))
        self.lbl_precio = tk.Label(top, text="NQ —", fg=ACC, bg=BG, font=("Segoe UI", 16, "bold"))
        self.lbl_precio.pack(side="left")
        self.lbl_meta = tk.Label(top, text="", fg=FG, bg=BG, font=("Segoe UI", 9))
        self.lbl_meta.pack(side="right")

        self.lbl_estado = tk.Label(root, text="", fg=WARN, bg=BG, font=("Segoe UI", 8))
        self.lbl_estado.pack(fill="x", padx=10)

        ctrl = tk.Frame(root, bg=BG)
        ctrl.pack(fill="x", padx=10, pady=2)
        self.topmost = tk.BooleanVar(value=True)
        tk.Checkbutton(
            ctrl,
            text="Siempre encima",
            variable=self.topmost,
            command=self._toggle_top,
            fg=FG,
            bg=BG,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=ACC,
            font=("Segoe UI", 8),
        ).pack(side="left")
        self.tg_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            ctrl,
            text="+ Telegram",
            variable=self.tg_var,
            fg=FG,
            bg=BG,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=ACC,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(8, 0))
        tk.Button(
            ctrl,
            text="↻ Ahora",
            command=self.refrescar,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(side="right")

        # ── coaching en vivo ──
        tk.Label(
            root,
            text="📊 Coaching del momento",
            fg=ACC,
            bg=BG,
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x", padx=10, pady=(6, 0))
        self.txt = scrolledtext.ScrolledText(
            root,
            height=16,
            wrap="word",
            bg="#161b22",
            fg=FG,
            font=("Consolas", 9),
            relief="flat",
            insertbackground=FG,
        )
        self.txt.pack(fill="both", expand=True, padx=10, pady=4)
        self.txt.configure(state="disabled")

        # ── evaluar propuesta ──
        ev = tk.LabelFrame(
            root, text=" 🧪 Evalúa tu propuesta ", fg=ACC, bg=BG, font=("Segoe UI", 9, "bold")
        )
        ev.pack(fill="x", padx=10, pady=4)
        fila1 = tk.Frame(ev, bg=BG)
        fila1.pack(fill="x", padx=6, pady=3)
        self.dir_var = tk.StringVar(value="BUY")
        ttk.Combobox(
            fila1, textvariable=self.dir_var, values=["BUY", "SELL"], width=6, state="readonly"
        ).pack(side="left")
        tk.Label(fila1, text="Stop", fg=FG, bg=BG, font=("Segoe UI", 8)).pack(
            side="left", padx=(8, 2)
        )
        self.stop_var = tk.StringVar()
        tk.Entry(
            fila1,
            textvariable=self.stop_var,
            width=9,
            bg="#161b22",
            fg=FG,
            insertbackground=FG,
            relief="flat",
        ).pack(side="left")
        tk.Label(fila1, text="Obj", fg=FG, bg=BG, font=("Segoe UI", 8)).pack(
            side="left", padx=(8, 2)
        )
        self.obj_var = tk.StringVar()
        tk.Entry(
            fila1,
            textvariable=self.obj_var,
            width=9,
            bg="#161b22",
            fg=FG,
            insertbackground=FG,
            relief="flat",
        ).pack(side="left")
        fila2 = tk.Frame(ev, bg=BG)
        fila2.pack(fill="x", padx=6, pady=3)
        self.tesis_var = tk.StringVar()
        tk.Entry(
            fila2,
            textvariable=self.tesis_var,
            bg="#161b22",
            fg=FG,
            insertbackground=FG,
            relief="flat",
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            fila2,
            text="Evaluar",
            command=self.on_eval,
            bg=ACC,
            fg="#06101f",
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(6, 0))
        tk.Button(
            ev,
            text="🔁 Revisar mis decisiones (learning loop)",
            command=self.on_revisar,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(fill="x", padx=6, pady=(0, 3))
        tk.Button(
            ev,
            text="📈 Reporte semanal (mis patrones de proceso)",
            command=self.on_reporte,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(fill="x", padx=6, pady=(0, 3))
        tk.Button(
            ev,
            text="🎓 Currículo (progreso por habilidad)",
            command=self.on_curriculo,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(fill="x", padx=6, pady=(0, 3))
        fila_esc = tk.Frame(ev, bg=ev["bg"])
        fila_esc.pack(fill="x", padx=6, pady=(0, 3))
        tk.Button(
            fila_esc,
            text="🏫 Escuela: mi lección",
            command=self.on_escuela,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            fila_esc,
            text="✅ Completar lección",
            command=self.on_escuela_completar,
            bg="#21262d",
            fg=OK,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))
        tk.Button(
            ev,
            text="📷 Subir foto del gráfico (enséñame a leerlo)",
            command=self.on_foto,
            bg="#21262d",
            fg=FG,
            relief="flat",
            font=("Segoe UI", 8),
        ).pack(fill="x", padx=6, pady=(0, 3))
        tk.Button(
            ev,
            text="🖥️ Analiza mi pantalla ahora (lee lo que veo)",
            command=self.on_pantalla,
            bg="#1f6feb",
            fg="#ffffff",
            relief="flat",
            font=("Segoe UI", 8, "bold"),
        ).pack(fill="x", padx=6, pady=(0, 3))
        tk.Button(
            ev,
            text="🎟️ Modo manual: usa tu cuenta Claude (sin coste API)",
            command=self.on_manual,
            bg="#21262d",
            fg=OK,
            relief="flat",
            font=("Segoe UI", 8, "bold"),
        ).pack(fill="x", padx=6, pady=(0, 5))

        # ── área de respuesta ──
        self.resp = scrolledtext.ScrolledText(
            root, height=8, wrap="word", bg="#0b0f14", fg=FG, font=("Consolas", 9), relief="flat"
        )
        self.resp.pack(fill="both", expand=False, padx=10, pady=(0, 8))
        self.resp.configure(state="disabled")

        self.refrescar()

    # ── helpers ──
    def _toggle_top(self):
        self.root.attributes("-topmost", self.topmost.get())

    def _set_text(self, widget, contenido):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", contenido)
        widget.configure(state="disabled")

    def _append_resp(self, contenido):
        self.resp.configure(state="normal")
        self.resp.insert("1.0", contenido + "\n\n")
        self.resp.configure(state="disabled")

    def _contexto_vision(self) -> str:
        """Contexto que se le pasa a la visión: el estado vivo que calculan los agentes de
        ATLAS + la tesis del alumno. Así el profesor contrasta el gráfico con los mismos datos."""
        partes = []
        try:
            partes.append(self.prof.contexto_para_vision())
        except Exception:
            pass
        tesis = self.tesis_var.get().strip()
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

    # ── ciclo de refresco ──
    def refrescar(self):
        try:
            e = self.prof.estado()
            reg = e["agentes"].get("RegimeAgent", {}).get("data", {}).get("regimen", "?")
            lo, hi = e["rango"]
            self.lbl_precio.config(text=f"NQ {e['precio']:,.2f}")
            self.lbl_meta.config(text=f"{reg}\nrango {lo:,.0f}–{hi:,.0f} | ops hoy {e['ops_hoy']}")
            if e["stale_min"] > 5:
                self.lbl_estado.config(
                    text=f"⏸ Datos con {e['stale_min']:.0f} min de antigüedad — "
                    "enciende ATLAS+IB para tiempo real",
                    fg=WARN,
                )
            else:
                self.lbl_estado.config(text="🟢 Datos en vivo", fg=OK)
            self._set_text(self.txt, self.prof.coaching_actual(html=False))
        except Exception as exc:
            self._set_text(
                self.txt,
                f"Error leyendo estado: {exc}\n\n"
                "¿Está ATLAS corriendo y la base de datos accesible?",
            )
        self.root.after(REFRESCO_MS, self.refrescar)

    def on_eval(self):
        tesis = self.tesis_var.get().strip()
        if not tesis:
            messagebox.showwarning(
                "Falta tesis",
                "Escribe tu tesis en una frase. Si no la puedes articular, no operes.",
            )
            return
        txt = self.prof.evaluar_propuesta(
            self.dir_var.get(),
            tesis,
            invalidacion=self._num(self.stop_var.get()),
            objetivo=self._num(self.obj_var.get()),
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
        self._append_resp(f"📷 Analizando {Path(ruta).name}… (puede tardar unos segundos)")

        def _trabajo():
            txt = self.vision.analizar_grafico(ruta, ctx)
            self.root.after(0, lambda: self._mostrar_foto(txt))

        threading.Thread(target=_trabajo, daemon=True).start()

    def _mostrar_foto(self, txt):
        self._append_resp(txt)
        if self.tg_var.get():
            send_telegram(txt)

    def on_pantalla(self):
        """Captura la pantalla completa y se la pasa al profesor para que enseñe a leerla.
        Oculta esta ventana antes de capturar para no salir en la foto."""
        if not self.vision.disponible:
            messagebox.showinfo(
                "Falta API key",
                "El análisis automático usa ANTHROPIC_API_KEY en .env (visión de Claude, "
                "cuesta por uso). Si no la tienes, usa el botón 🎟️ «Modo manual»: hace lo "
                "mismo gratis con tu cuenta de Claude.",
            )
            return
        ctx = self._contexto_vision()  # estado vivo de ATLAS + tesis del alumno
        self._append_resp("🖥️ Capturando tu pantalla y analizando… (puede tardar unos segundos)")
        self.root.withdraw()  # ocúltate para no aparecer en la captura
        # da ~150ms a que el sistema borre la ventana antes de capturar
        self.root.after(150, lambda: self._capturar_y_analizar(ctx))

    def _capturar_y_analizar(self, ctx):
        try:
            img_bytes = self.vision.capturar_pantalla()
        except Exception as exc:
            self.root.deiconify()
            self._append_resp(f"⚠️ No se pudo capturar la pantalla: {exc}")
            return
        self.root.deiconify()  # vuelve a mostrar la ventana ya capturada

        def _trabajo():
            txt = self.vision.analizar_imagen_bytes(img_bytes, ctx)
            self.root.after(0, lambda: self._mostrar_foto(txt))

        threading.Thread(target=_trabajo, daemon=True).start()

    def on_manual(self):
        """Modo GRATIS: captura la pantalla, genera el prompt (reglas + contexto vivo) y lo
        deja en el portapapeles para que lo pegues en claude.ai con tu suscripción y adjuntes
        la captura. No usa la API de pago ni necesita ANTHROPIC_API_KEY."""
        self._append_resp("🎟️ Preparando modo manual (tu cuenta Claude)…")
        self.root.withdraw()  # ocúltate para no salir en la captura
        self.root.after(150, self._preparar_manual)

    def _preparar_manual(self):
        try:
            img_bytes = self.vision.capturar_pantalla()
        except Exception as exc:
            self.root.deiconify()
            self._append_resp(
                f"⚠️ No se pudo capturar la pantalla: {exc}\n"
                "(El modo manual necesita Pillow: pip install pillow.)"
            )
            return
        self.root.deiconify()
        try:
            ruta = self.vision.guardar_png(img_bytes, CAPTURAS_DIR)
        except Exception as exc:
            self._append_resp(f"⚠️ No se pudo guardar la captura: {exc}")
            return
        self._entregar_manual(ruta)

    def _entregar_manual(self, ruta: Path):
        """Genera el prompt (reglas + contexto vivo + tesis), lo copia al portapapeles, abre
        claude.ai y la carpeta de la imagen, y muestra las instrucciones. Compartido por la
        captura de pantalla (🎟️) y por subir una foto sin API key. No usa la API de pago."""
        import os
        import webbrowser

        prompt = self.vision.prompt_manual(self._contexto_vision())
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update()  # fuerza a que el portapapeles persista al cerrar
            copiado = "✅ Prompt copiado al portapapeles (Ctrl+V para pegarlo)."
        except Exception:
            copiado = "⚠️ No pude copiar al portapapeles — copia el prompt del texto de abajo."
        try:
            os.startfile(ruta.parent)  # abre la carpeta para arrastrar la imagen  # noqa: S606
        except Exception:
            pass
        try:
            webbrowser.open("https://claude.ai/new")
        except Exception:
            pass

        self._append_resp(
            "🎟️ MODO MANUAL — usa tu cuenta Claude (sin coste de API):\n"
            f"{copiado}\n"
            f"📸 Imagen:\n   {ruta}\n\n"
            "Pasos:\n"
            "1. En la pestaña de claude.ai que abrí, PEGA (Ctrl+V) el prompt en el chat.\n"
            "2. Adjunta la imagen: arrástrala desde la carpeta que abrí (o usa el clip 📎).\n"
            "3. Envía. Claude te enseñará a leer el gráfico con tu suscripción.\n\n"
            "── Prompt (por si el portapapeles se sobrescribe) ──\n"
            f"{prompt}"
        )

    def on_revisar(self):
        revs = self.prof.revisar_decisiones()
        if not revs:
            self._append_resp(
                "🔁 Nada listo para revisar todavía (las decisiones necesitan mercado posterior)."
            )
            return
        for r in revs:
            self._append_resp(r)
            if self.tg_var.get():
                send_telegram(r)

    def on_reporte(self):
        """Reporte de práctica deliberada: agrega tus decisiones y te muestra tus patrones de
        proceso (cuadrantes, fricciones recurrentes, foco de la semana). En hilo para no
        congelar la UI; el envío a Telegram también va en el hilo (es de red)."""
        self._append_resp("📈 Generando reporte de práctica deliberada…")
        enviar_tg = self.tg_var.get()

        def _trabajo():
            try:
                txt = self.prof.reporte_semanal(dias=7, html=False)
                if enviar_tg:
                    send_telegram(self.prof.reporte_semanal(dias=7, html=True))
            except Exception as exc:
                txt = f"⚠️ No se pudo generar el reporte: {exc}"
            self.root.after(0, lambda: self._append_resp(txt))

        threading.Thread(target=_trabajo, daemon=True).start()

    def on_curriculo(self):
        """Currículo: progreso por habilidad (no por PnL). En hilo, igual que el reporte."""
        self._append_resp("🎓 Generando currículo (progreso por habilidad)…")
        enviar_tg = self.tg_var.get()

        def _trabajo():
            try:
                txt = self.prof.reporte_curriculo(dias=30, html=False)
                if enviar_tg:
                    send_telegram(self.prof.reporte_curriculo(dias=30, html=True))
            except Exception as exc:
                txt = f"⚠️ No se pudo generar el currículo: {exc}"
            self.root.after(0, lambda: self._append_resp(txt))

        threading.Thread(target=_trabajo, daemon=True).start()

    def on_escuela(self):
        """Escuela del Profesor: muestra la lección actual del mentor desde cero."""
        try:
            from core import escuela

            lec = escuela.leccion_actual()
            txt = (
                escuela.render_leccion(lec)
                if lec
                else "🎓 Escuela completa.\n\n" + escuela.render_progreso()
            )
        except Exception as exc:
            txt = f"⚠️ Escuela no disponible: {exc}"
        self._append_resp(txt)

    def on_escuela_completar(self):
        """Intenta completar la lección actual (las de tarea se verifican con datos)."""
        try:
            from core import escuela

            _ok, txt = escuela.completar()
        except Exception as exc:
            txt = f"⚠️ Escuela no disponible: {exc}"
        self._append_resp(txt)


def main():
    root = tk.Tk()
    ProfesorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
