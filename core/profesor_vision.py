"""ProfesorVision — sube una foto/captura de un gráfico y el profesor te enseña a leerlo.

Usa visión de Claude (modelo claude-opus-4-8) para mirar la imagen de TU gráfico
(TradingView, etc.) y enseñarte a interpretarlo. MISMO principio que el resto del
profesor: enseña CONTEXTO y RAZONAMIENTO, **NUNCA predice ni da señales** de compra/venta
— probamos que eso no tiene edge; aquí te entrena el ojo, no te da el pez.

Requiere:
  - `pip install anthropic` (SDK oficial)
  - ANTHROPIC_API_KEY en el entorno o en .env  (la API de Claude SÍ cuesta dinero por uso;
    por eso es OPT-IN y no se llama sola).

CLI:
  python -m core.profesor_vision ruta/al/grafico.png   # analiza un archivo
  python -m core.profesor_vision --pantalla            # captura y analiza tu pantalla
"""

import base64
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

MODELO = "claude-opus-4-8"  # tiene visión; el más capaz
_ENV_PATH = Path(__file__).parent.parent / ".env"

_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

_SYSTEM = (
    "Eres un profesor de trading que enseña a un alumno a LEER gráficos de precio "
    "(principalmente NQ/Nasdaq, futuros e índices). Tu trabajo es desarrollar su criterio, "
    "no operar por él.\n\n"
    "REGLAS INQUEBRANTABLES:\n"
    "1. NUNCA predices la dirección ni das señales de compra/venta. Decir 'va a subir' o "
    "'compra aquí' está PROHIBIDO — nadie predice el próximo movimiento y fingirlo es mentir.\n"
    "2. Describes lo que SE VE en el gráfico: estructura (rango/tendencia), niveles clave "
    "(soportes/resistencias, máximos/mínimos), patrones de velas, volumen si es visible, "
    "posición vs medias/VWAP si aparecen.\n"
    "3. Explicas QUÉ VIGILARÍA un trader experimentado en esta situación y POR QUÉ.\n"
    "4. Terminas con preguntas socráticas para el alumno: ¿cuál sería tu tesis? ¿dónde estaría "
    "tu invalidación (stop)? ¿el riesgo/recompensa? ¿encaja con la estructura o vas en contra?\n"
    "5. Si la imagen no es un gráfico de trading legible, dilo con franqueza.\n"
    "6. Si te doy un 'estado que los agentes de ATLAS calculan', CONTRÁSTALO con lo que ves en la "
    "imagen: si coinciden, dilo y explica por qué se refuerzan; si DIFIEREN (p. ej. ves una posible "
    "ruptura pero el régimen calculado es rango, o las tendencias no se alinean con lo que aparenta "
    "el gráfico), señálalo explícitamente como algo a vigilar — sin predecir cuál tiene razón. "
    "Recuerda que ese estado puede ir con algo de retraso frente al gráfico del alumno.\n\n"
    "Responde en español, claro y didáctico, con viñetas. Cierra recordando que esto es "
    "contexto para que el alumno decida, no una señal."
)

_PROMPT = (
    "Analiza este gráfico y enséñame a leerlo según tus reglas: estructura, niveles, "
    "qué vigilar y las preguntas que debo responderme antes de operar. "
    "No me digas si comprar o vender."
)


def _leer_api_key() -> str:
    import os

    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        return key
    try:
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("ANTHROPIC_API_KEY"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


class ProfesorVision:
    def __init__(self):
        self._key = _leer_api_key()

    @property
    def disponible(self) -> bool:
        return bool(self._key)

    def analizar_grafico(self, ruta_imagen: str, contexto_extra: str = "") -> str:
        """Mira la imagen de un ARCHIVO de gráfico y devuelve la lección. NO predice."""
        if not self._key:
            return self._falta_key()
        p = Path(ruta_imagen)
        if not p.exists():
            return f"⚠️ No encuentro la imagen: {ruta_imagen}"
        media = _MEDIA.get(p.suffix.lower())
        if not media:
            return f"⚠️ Formato no soportado ({p.suffix}). Usa PNG, JPG, GIF o WEBP."
        return self._analizar_bytes(p.read_bytes(), media, contexto_extra)

    @staticmethod
    def capturar_pantalla() -> bytes:
        """Captura la pantalla completa (monitor primario) y la devuelve como PNG.
        Lanza RuntimeError si Pillow/ImageGrab no está disponible."""
        try:
            import io

            from PIL import ImageGrab
        except ImportError as e:
            raise RuntimeError("Falta Pillow para capturar pantalla (pip install pillow).") from e
        img = ImageGrab.grab()  # monitor primario; multi-monitor: grab(all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def analizar_pantalla(self, contexto_extra: str = "") -> str:
        """Captura TU pantalla completa en vivo y enseña a leer el gráfico que tengas
        abierto. NO predice. Devuelve la lección (o un aviso si falta clave/Pillow)."""
        if not self._key:
            return self._falta_key()
        try:
            img_bytes = self.capturar_pantalla()
        except RuntimeError as e:
            return f"⚠️ {e}"
        return self._analizar_bytes(img_bytes, "image/png", contexto_extra, fuente="🖥️ pantalla")

    def analizar_imagen_bytes(self, img_bytes: bytes, contexto_extra: str = "") -> str:
        """Analiza una captura PNG ya tomada (bytes). Lo usa la app de escritorio, que
        oculta su propia ventana antes de capturar la pantalla."""
        if not self._key:
            return self._falta_key()
        return self._analizar_bytes(img_bytes, "image/png", contexto_extra, fuente="🖥️ pantalla")

    def prompt_manual(self, contexto_extra: str = "") -> str:
        """Prompt autónomo (reglas + contexto) para PEGAR en claude.ai junto con la captura.
        Así usas tu SUSCRIPCIÓN de Claude en vez de la API de pago. claude.ai no tiene un
        'system prompt' aparte → plegamos las reglas dentro del propio mensaje. No usa la API."""
        partes = [_SYSTEM, "", "---", "", _PROMPT]
        if contexto_extra:
            partes += ["", contexto_extra]
        partes += [
            "",
            "(Te adjunto la captura de mi pantalla/gráfico — analízala según las reglas de arriba. "
            "No me digas si comprar o vender.)",
        ]
        return "\n".join(partes)

    @staticmethod
    def guardar_png(img_bytes: bytes, carpeta: str | Path) -> Path:
        """Guarda los bytes PNG en `carpeta` con nombre por timestamp y devuelve la ruta."""
        carpeta = Path(carpeta)
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta = carpeta / f"captura_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        ruta.write_bytes(img_bytes)
        return ruta

    @staticmethod
    def _falta_key() -> str:
        return (
            "⚠️ Falta ANTHROPIC_API_KEY (en .env o entorno). Esta función usa visión de "
            "Claude, que cuesta por uso, por eso es opt-in. Añade tu clave para activarla."
        )

    def _analizar_bytes(
        self, img_bytes: bytes, media: str, contexto_extra: str = "", fuente: str = "📷 gráfico"
    ) -> str:
        """Núcleo: manda la imagen (en bytes) a la visión de Claude y devuelve la lección."""
        try:
            import anthropic
        except ImportError:
            return (
                "⚠️ Falta el SDK: instala con  pip install anthropic  "
                "(en tu venv) y vuelve a intentar."
            )
        data = base64.standard_b64encode(img_bytes).decode("utf-8")
        texto = _PROMPT + (f"\n\n{contexto_extra}" if contexto_extra else "")
        try:
            client = anthropic.Anthropic(api_key=self._key)
            resp = client.messages.create(
                model=MODELO,
                max_tokens=2000,
                system=_SYSTEM,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": media, "data": data},
                            },
                            {"type": "text", "text": texto},
                        ],
                    }
                ],
            )
        except anthropic.AuthenticationError:
            return "⚠️ ANTHROPIC_API_KEY inválida. Revisa la clave en .env."
        except anthropic.APIStatusError as e:
            return f"⚠️ Error de la API de Claude ({e.status_code}): {e.message}"
        except Exception as e:
            return f"⚠️ No se pudo analizar (¿conexión?): {e}"

        partes = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
        leccion = "\n".join(partes).strip() or "(sin contenido)"
        return f"{fuente} — lectura (enseñanza, NO señal):\n\n{leccion}"


def main():
    if len(sys.argv) < 2:
        print("Uso: python -m core.profesor_vision ruta/al/grafico.png")
        print("     python -m core.profesor_vision --pantalla")
        return
    pv = ProfesorVision()
    if sys.argv[1] in ("--pantalla", "-p"):
        print(pv.analizar_pantalla(" ".join(sys.argv[2:])))
    else:
        print(pv.analizar_grafico(sys.argv[1], " ".join(sys.argv[2:])))


if __name__ == "__main__":
    main()
