"""ProfesorVision — sube una foto/captura de un gráfico y el profesor te enseña a leerlo.

Usa visión de Claude (modelo claude-opus-4-8) para mirar la imagen de TU gráfico
(TradingView, etc.) y enseñarte a interpretarlo. MISMO principio que el resto del
profesor: enseña CONTEXTO y RAZONAMIENTO, **NUNCA predice ni da señales** de compra/venta
— probamos que eso no tiene edge; aquí te entrena el ojo, no te da el pez.

Dos formas de análisis AUTOMÁTICO (se elige sola por las keys presentes en .env):
  A) Proveedor compatible con OpenAI (p. ej. NVIDIA build.nvidia.com — modelos con
     visión GRATIS). Config en .env:
       - NVIDIA_API_KEY=...   (o VISION_API_KEY=...)   ← activa este backend
       - VISION_BASE_URL=...  (opcional; por defecto el endpoint de NVIDIA)
       - VISION_MODEL=...     (opcional; por defecto un VLM de NVIDIA)
     No requiere el SDK de openai — se llama por HTTP con `requests`.
  B) Visión de Claude (la más capaz, pero la API de Anthropic CUESTA por uso):
       - `pip install anthropic`
       - ANTHROPIC_API_KEY=... en .env

Si NO hay ninguna key, la app cae al MODO MANUAL (pegar en claude.ai con tu
suscripción, gratis). Prioridad: OpenAI-compatible (NVIDIA) → Anthropic → manual.

CLI:
  python -m core.profesor_vision ruta/al/grafico.png   # analiza un archivo
  python -m core.profesor_vision --pantalla            # captura y analiza tu pantalla
"""

import base64
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

MODELO = "claude-opus-4-8"  # modelo Anthropic (visión); el más capaz
_ENV_PATH = Path(os.environ.get("ATLAS_HOME") or Path(__file__).parent.parent) / ".env"

# ── Backend compatible con OpenAI (NVIDIA por defecto) ──────────────────────────
# NVIDIA (build.nvidia.com) expone una API compatible con la de OpenAI y ofrece
# modelos con visión gratis. Cualquier proveedor compatible-OpenAI sirve con solo
# cambiar VISION_BASE_URL / VISION_MODEL en .env.
_OPENAI_KEY_NAMES = ("VISION_API_KEY", "NVIDIA_API_KEY")
_DEFAULT_VISION_BASE_URL = "https://integrate.api.nvidia.com/v1"
# Llama 4 Maverick: en pruebas fue el unico VLM gratis de NVIDIA que (a) leyo bien
# graficos reales sin inventar indicadores inexistentes y (b) reconocio cuando la
# imagen NO era un grafico (en vez de alucinar niveles). llama-3.2-90b y nemotron-vl
# alucinaban un analisis completo sobre una captura sin grafico. Cambiable con VISION_MODEL.
_DEFAULT_VISION_MODEL = "meta/llama-4-maverick-17b-128e-instruct"
# NVIDIA acepta imágenes inline hasta ~180KB en base64; por encima hay que reducir.
_MAX_IMG_B64_BYTES = 180_000

# Marcador interno: el backend de pago se quedó SIN créditos o alcanzó el límite de
# uso → la app lo detecta para caer automáticamente al modo manual (claude.ai gratis).
# Va como prefijo del texto devuelto; usa \x00 para no colisionar con contenido real.
SIN_CREDITOS = "\x00__SIN_CREDITOS__\x00"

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


def _env(nombre: str) -> str:
    """Lee una variable del entorno o, si falta, del archivo .env. Devuelve '' si no está."""
    import os

    val = os.environ.get(nombre, "").strip()
    if val:
        return val
    try:
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(nombre) and "=" in line:
                # evita que "NVIDIA_API_KEY_X" matchee "NVIDIA_API_KEY"
                clave = line.split("=", 1)[0].strip()
                if clave == nombre:
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _leer_config() -> dict:
    """Elige el backend de visión según las keys presentes.
    Prioridad: compatible-OpenAI (NVIDIA) → Anthropic → ninguno (modo manual).
    Devuelve {"proveedor", "key", "base_url", "model"} (proveedor='' si no hay key)."""
    for nombre in _OPENAI_KEY_NAMES:
        key = _env(nombre)
        if key:
            return {
                "proveedor": "openai",
                "key": key,
                "base_url": _env("VISION_BASE_URL") or _DEFAULT_VISION_BASE_URL,
                "model": _env("VISION_MODEL") or _DEFAULT_VISION_MODEL,
            }
    key = _env("ANTHROPIC_API_KEY")
    if key:
        return {"proveedor": "anthropic", "key": key, "base_url": "", "model": MODELO}
    return {"proveedor": "", "key": "", "base_url": "", "model": ""}


class ProfesorVision:
    def __init__(self):
        self._cfg = _leer_config()
        self._key = self._cfg["key"]  # compat: la app y el código viejo leen _key

    @property
    def disponible(self) -> bool:
        return bool(self._cfg["proveedor"])

    @property
    def backend(self) -> str:
        """'openai' (NVIDIA/compatible), 'anthropic' o '' si no hay ninguno."""
        return self._cfg["proveedor"]

    @staticmethod
    def es_sin_creditos(texto: str) -> bool:
        """True si el análisis falló por falta de créditos/límite del proveedor de pago
        → la app debe caer a modo manual."""
        return isinstance(texto, str) and texto.startswith(SIN_CREDITOS)

    @staticmethod
    def sin_marcador(texto: str) -> str:
        """Quita el marcador interno SIN_CREDITOS para mostrar el mensaje limpio."""
        if isinstance(texto, str) and texto.startswith(SIN_CREDITOS):
            return texto[len(SIN_CREDITOS) :]
        return texto

    def analizar_grafico(self, ruta_imagen: str, contexto_extra: str = "") -> str:
        """Mira la imagen de un ARCHIVO de gráfico y devuelve la lección. NO predice."""
        if not self._key:
            return self._falta_key()
        p = Path(ruta_imagen)
        if not p.exists():
            return f"! No encuentro la imagen: {ruta_imagen}"
        media = _MEDIA.get(p.suffix.lower())
        if not media:
            return f"! Formato no soportado ({p.suffix}). Usa PNG, JPG, GIF o WEBP."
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
            return f"! {e}"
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
            "! No hay backend de visión configurado. Opciones en .env:\n"
            "  • NVIDIA_API_KEY=...  → análisis automático GRATIS (build.nvidia.com).\n"
            "  • ANTHROPIC_API_KEY=...  → visión de Claude (mejor calidad, cuesta por uso).\n"
            "O usa «Modo manual»: pega el prompt en claude.ai con tu suscripción (gratis)."
        )

    # ── Despachador ─────────────────────────────────────────────────────────────
    def _analizar_bytes(
        self, img_bytes: bytes, media: str, contexto_extra: str = "", fuente: str = "📷 gráfico"
    ) -> str:
        """Manda la imagen al backend configurado y devuelve la lección. NO predice."""
        if self._cfg["proveedor"] == "openai":
            return self._analizar_bytes_openai(img_bytes, media, contexto_extra, fuente)
        if self._cfg["proveedor"] == "anthropic":
            return self._analizar_bytes_anthropic(img_bytes, media, contexto_extra, fuente)
        return self._falta_key()

    @staticmethod
    def _reducir_imagen(img_bytes: bytes, media: str) -> tuple[str, str]:
        """Devuelve (base64, media_type) reduciendo la imagen si su base64 excede el
        límite inline de NVIDIA (~180KB). Reencoda a JPEG y baja resolución/calidad
        hasta entrar. Si Pillow no está, devuelve el original tal cual."""
        b64 = base64.standard_b64encode(img_bytes).decode("utf-8")
        if len(b64) <= _MAX_IMG_B64_BYTES:
            return b64, media
        try:
            import io

            from PIL import Image
        except ImportError:
            return b64, media  # sin Pillow no podemos reducir; que el proveedor decida
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        lado_max = 1600
        for _ in range(6):
            w, h = img.size
            if max(w, h) > lado_max:
                escala = lado_max / max(w, h)
                img = img.resize((int(w * escala), int(h * escala)), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=75)
            nuevo = base64.standard_b64encode(buf.getvalue()).decode("utf-8")
            if len(nuevo) <= _MAX_IMG_B64_BYTES:
                return nuevo, "image/jpeg"
            lado_max = int(lado_max * 0.8)  # aún grande → reducir más
        return nuevo, "image/jpeg"  # el mejor esfuerzo alcanzado

    def _analizar_bytes_openai(
        self, img_bytes: bytes, media: str, contexto_extra: str = "", fuente: str = "📷 gráfico"
    ) -> str:
        """Backend compatible con OpenAI (NVIDIA por defecto). Llama por HTTP, sin SDK."""
        import requests

        data, media = self._reducir_imagen(img_bytes, media)
        texto = _PROMPT + (f"\n\n{contexto_extra}" if contexto_extra else "")
        url = self._cfg["base_url"].rstrip("/") + "/chat/completions"
        payload = {
            "model": self._cfg["model"],
            "max_tokens": 2000,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": texto},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{media};base64,{data}"},
                        },
                    ],
                },
            ],
        }
        headers = {
            "Authorization": f"Bearer {self._cfg['key']}",
            "Accept": "application/json",
        }
        try:
            # 180s: los endpoints gratis de NVIDIA pueden tardar en el primer request
            # tras un rato inactivo (arranque en frío del modelo).
            r = requests.post(url, headers=headers, json=payload, timeout=180)
        except Exception as e:
            return f"! No se pudo conectar al proveedor de visión (¿internet?): {e}"
        if r.status_code == 401:
            return "! API key de visión inválida (revisa NVIDIA_API_KEY/VISION_API_KEY en .env)."
        if r.status_code == 404:
            return (
                f"! Modelo no encontrado: {self._cfg['model']}. Ajusta VISION_MODEL en .env "
                "a un modelo con visión válido del proveedor."
            )
        # Sin créditos / límite de uso alcanzado → la app cae a modo manual.
        cuerpo = (r.text or "").lower()
        if r.status_code in (402, 429) or (
            r.status_code == 403
            and any(w in cuerpo for w in ("credit", "quota", "exceeded", "insufficient", "limit"))
        ):
            return SIN_CREDITOS + "NVIDIA sin créditos o límite de uso alcanzado."
        if r.status_code >= 400:
            detalle = r.text[:300]
            return f"! Error del proveedor de visión ({r.status_code}): {detalle}"
        try:
            leccion = r.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            return f"! Respuesta inesperada del proveedor de visión: {e}"
        leccion = leccion or "(sin contenido)"
        return f"{fuente} — lectura (enseñanza, NO señal):\n\n{leccion}"

    def _analizar_bytes_anthropic(
        self, img_bytes: bytes, media: str, contexto_extra: str = "", fuente: str = "📷 gráfico"
    ) -> str:
        """Núcleo: manda la imagen (en bytes) a la visión de Claude y devuelve la lección."""
        try:
            import anthropic
        except ImportError:
            return (
                "! Falta el SDK: instala con  pip install anthropic  "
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
            return "! ANTHROPIC_API_KEY inválida. Revisa la clave en .env."
        except anthropic.APIStatusError as e:
            return f"! Error de la API de Claude ({e.status_code}): {e.message}"
        except Exception as e:
            return f"! No se pudo analizar (¿conexión?): {e}"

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
        res = pv.analizar_pantalla(" ".join(sys.argv[2:]))
    else:
        res = pv.analizar_grafico(sys.argv[1], " ".join(sys.argv[2:]))
    if ProfesorVision.es_sin_creditos(res):
        print(ProfesorVision.sin_marcador(res))
        print(
            "→ Sin créditos en el backend automático. Usa la app (botón «Modo manual») "
            "para analizarlo gratis con tu suscripción de Claude."
        )
    else:
        print(res)


if __name__ == "__main__":
    main()
