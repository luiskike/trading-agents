"""Test: registrar_observacion_vela escribe correctamente en el vault de Obsidian."""
import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.atlas_profesor import ATLASProfesor

prof = ATLASProfesor()
print(f"obsidian.activo : {prof.activo}")
print(f"vault_path      : {prof.vault_path}")
print(f"vault existe    : {prof.vault_path.exists()}")

# Forzar activo aunque esté apagado en config para poder testear
if not prof.activo:
    print("AVISO: obsidian.activo=false — forzando para el test")
    prof._activo = True

# ── 3 velas de prueba ────────────────────────────────────────────────────────
casos = [
    ("BUY",  0.67, "TENDENCIA_ALCISTA", "NUEVA_YORK",   1.8, "ALCISTA"),
    ("HOLD", 0.48, "RANGO_LATERAL",     "ALMUERZO_NY",  0.9, "MIXTO"),
    ("SELL", 0.72, "ALTA_VOLATILIDAD",  "CIERRE_NY",    2.3, "BAJISTA"),
]

fecha = datetime.now(timezone.utc).strftime("%Y-%m-%d")
archivo = prof.vault_path / "Observaciones" / f"{fecha}.md"

# Borrar archivo previo del día para partir limpio
if archivo.exists():
    archivo.unlink()
    print(f"Archivo anterior borrado: {archivo}")

for senal, conf, regimen, sesion, vol, tend in casos:
    ts = str(datetime.now(timezone.utc))
    precio = 21_045.50 + casos.index((senal, conf, regimen, sesion, vol, tend)) * 10
    prof.registrar_observacion_vela(
        ts=ts,
        precio=precio,
        senal=senal,
        confianza=conf,
        contexto={
            "regimen":            regimen,
            "sesion":             sesion,
            "volumen_relativo":   vol,
            "tendencia_consenso": tend,
            "tendencia_1h":       tend,
        }
    )
    print(f"  Vela registrada: {senal} {conf:.0%} | {regimen}")

# ── Verificar resultado ──────────────────────────────────────────────────────
print()
print(f"Archivo: {archivo}")
print(f"Existe : {archivo.exists()}")

if archivo.exists():
    contenido = archivo.read_text(encoding="utf-8")
    lineas = contenido.strip().split("\n")
    # H1 + linea vacia + cabecera + separador + 3 datos = 7
    print(f"Lineas : {len(lineas)} (esperadas 7)")
    print()

    # Validaciones
    assert "# Observaciones" in contenido, "Falta encabezado H1"
    assert "| Hora UTC |" in contenido,    "Falta cabecera de tabla"
    assert "BUY"  in contenido,            "Falta fila BUY"
    assert "HOLD" in contenido,            "Falta fila HOLD"
    assert "SELL" in contenido,            "Falta fila SELL"
    assert "ALCISTA" in contenido,         "Falta tendencia ALCISTA"
    data_rows = [l for l in lineas if l.startswith("| ") and "Hora" not in l and "---" not in l]
    assert len(data_rows) == 3, f"Esperadas 3 filas de datos, encontradas {len(data_rows)}"
    print()
    print("TODAS LAS VALIDACIONES OK")
else:
    print("ERROR: el archivo no fue creado")
    sys.exit(1)
