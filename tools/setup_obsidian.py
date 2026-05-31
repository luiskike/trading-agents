"""Crea la estructura del vault Obsidian para ATLAS y actualiza config.yaml."""
import sys
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"


def _leer_vault_path() -> Path:
    try:
        cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        p = cfg.get("obsidian", {}).get("vault_path")
        if p:
            return Path(p)
    except Exception:
        pass
    return Path(r"C:\ATLAS-Knowledge")


def crear_estructura(vault: Path):
    carpetas = [
        vault / "Operaciones",
        vault / "Sesiones",
        vault / "Patrones",
        vault / "Lecciones",
        vault / "RAW" / "articulos",
        vault / "RAW" / "videos",
        vault / "RAW" / "notas-personales",
        vault / "Wiki",
    ]
    for c in carpetas:
        c.mkdir(parents=True, exist_ok=True)
        print(f"  OK  {c}")


def crear_indice(vault: Path):
    hoy = datetime.now().strftime("%Y-%m-%d")
    contenido = f"""# ATLAS Knowledge Base

**Creado:** {hoy}

> Base de conocimiento del motor de trading autónomo ATLAS — NQ Futures.
> Cada operación genera una nota automática con la lección aprendida.

---

## Estructura del vault

| Carpeta | Descripción |
|---------|-------------|
| [[Operaciones/]] | Una nota por operación con contexto completo de agentes, MAE/MFE y lección |
| [[Sesiones/]] | Resúmenes diarios y semanales: rango NQ, operaciones del día, PnL |
| [[Patrones/]] | Patrones detectados por RegimeAgent clasificados por régimen de mercado |
| [[Lecciones/]] | Lecciones consolidadas extraídas de múltiples operaciones |
| [[RAW/]] | Material externo: artículos, notas de videos, apuntes personales |
| [[Wiki/]] | Referencia: estrategias activas, pesos del torneo, glosario |

---

## Links rápidos

- [[Wiki/estrategias]] — Rendimiento actual de cada estrategia
- [[Sesiones/resumen-semana-{hoy}]] — Último resumen semanal
- [[Lecciones/]] — Lecciones acumuladas

---

## Cómo leer una nota de operación

Cada nota en `Operaciones/` contiene:
1. **Resumen** — precio entrada/salida, PnL, duración
2. **Por qué entró ATLAS** — score técnico, prob LSTM, régimen, sesión
3. **Votos de estrategias** — qué votó cada estrategia
4. **MAE / MFE** — cuánto fue en contra y a favor durante la operación
5. **Lección aprendida** — contradicciones detectadas automáticamente

---
*Generado automáticamente por ATLAS — Motor de Trading Autónomo NQ*
"""
    ruta = vault / "indice-general.md"
    ruta.write_text(contenido, encoding="utf-8")
    print(f"  OK  {ruta}")


def crear_wiki_estrategias(vault: Path):
    contenido = """# Estrategias activas — Rendimiento

| Estrategia | PF Backtesting | Estado | Wins | Losses | PnL total |
|------------|---------------|--------|------|--------|-----------|
| ORB | — | activa | 0 | 0 | $0 |
| VWAP | — | activa | 0 | 0 | $0 |
| SupplyDemand | — | activa | 0 | 0 | $0 |
| EMA | PF=0.92 | desactivada | — | — | — |
| FirstPullback | PF=0.80 | desactivada | — | — | — |

*Esta tabla se actualiza automáticamente por ATLASProfesor después de cada operación.*
"""
    ruta = vault / "Wiki" / "estrategias.md"
    ruta.write_text(contenido, encoding="utf-8")
    print(f"  OK  {ruta}")


def actualizar_config(vault: Path):
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if "obsidian" not in cfg:
        cfg["obsidian"] = {
            "vault_path": str(vault).replace("\\", "\\\\"),
            "activo": True,
        }
        CONFIG_PATH.write_text(
            yaml.dump(cfg, allow_unicode=True, default_flow_style=False),
            encoding="utf-8",
        )
        print(f"  OK  config.yaml actualizado con sección obsidian")
    else:
        print(f"  --  config.yaml ya tiene sección obsidian, sin cambios")


def main():
    vault = _leer_vault_path()
    print(f"\nCreando vault en: {vault}\n")

    print("Carpetas:")
    crear_estructura(vault)

    print("\nÍndice general:")
    crear_indice(vault)

    print("\nWiki estrategias:")
    crear_wiki_estrategias(vault)

    print("\nconfig.yaml:")
    actualizar_config(vault)

    print(f"\nVault listo en: {vault}")
    print("Abre Obsidian > Open folder as vault > selecciona esa ruta.\n")


if __name__ == "__main__":
    main()
