"""ProfesorVision — sube una foto/captura de un gráfico y el profesor te enseña a leerlo.

Usa visión de Claude (modelo claude-opus-4-8) para mirar la imagen de TU gráfico
(TradingView, etc.) y enseñarte a interpretarlo. MISMO principio que el resto del
profesor: enseña CONTEXTO y RAZONAMIENTO, **NUNCA predice ni da señales** de compra/venta
— probamos que eso no tiene edge; aquí te entrena el ojo, no te da el pez.

Requiere:
  - `pip install anthropic` (SDK oficial)
  - ANTHROPIC_API_KEY en el entorno o en .env  (la API de Claude SÍ cuesta dinero por uso;
    por eso es OPT-IN y no se llama sola).

CLI: python -m core.profesor_vision ruta/al/grafico.png
"""

import base64
import sys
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
    "5. Si la imagen no es un gráfico de trading legible, dilo con franqueza.\n\n"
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
        """Mira la imagen del gráfico y devuelve la lección. NO predice."""
        if not self._key:
            return (
                "⚠️ Falta ANTHROPIC_API_KEY (en .env o entorno). Esta función usa visión de "
                "Claude, que cuesta por uso, por eso es opt-in. Añade tu clave para activarla."
            )
        p = Path(ruta_imagen)
        if not p.exists():
            return f"⚠️ No encuentro la imagen: {ruta_imagen}"
        media = _MEDIA.get(p.suffix.lower())
        if not media:
            return f"⚠️ Formato no soportado ({p.suffix}). Usa PNG, JPG, GIF o WEBP."
        try:
            import anthropic
        except ImportError:
            return (
                "⚠️ Falta el SDK: instala con  pip install anthropic  "
                "(en tu venv) y vuelve a intentar."
            )

        data = base64.standard_b64encode(p.read_bytes()).decode("utf-8")
        texto = _PROMPT + (f"\n\nContexto que te doy: {contexto_extra}" if contexto_extra else "")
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
        return f"📷 Lectura del gráfico (enseñanza, NO señal):\n\n{leccion}"


def main():
    if len(sys.argv) < 2:
        print("Uso: python -m core.profesor_vision ruta/al/grafico.png")
        return
    pv = ProfesorVision()
    print(pv.analizar_grafico(sys.argv[1], " ".join(sys.argv[2:])))


if __name__ == "__main__":
    main()
