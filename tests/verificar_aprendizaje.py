"""Verificación del estado de aprendizaje de ATLAS."""

import sqlite3
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))

SEP = "=" * 55
SEP2 = "-" * 55

# ── 1. Operaciones cerradas en SQLite ─────────────────────────────────────────
print(SEP)
print("1. OPERACIONES CERRADAS EN SQLITE")
print(SEP2)

conn = sqlite3.connect("storage/trading.db")
cur = conn.cursor()

cur.execute("""
    SELECT id, direccion, estrategia_principal,
           precio_entrada, precio_salida, pnl, motivo_cierre,
           fecha_apertura, fecha_cierre
    FROM trades
    WHERE fecha_cierre IS NOT NULL AND pnl IS NOT NULL
    ORDER BY id
""")
trades = cur.fetchall()

if not trades:
    print("  Sin operaciones cerradas.")
else:
    wins = sum(1 for t in trades if float(t[5]) > 0)
    losses = sum(1 for t in trades if float(t[5]) < 0)
    pnl_total = sum(float(t[5]) for t in trades)
    wr = wins / len(trades) * 100 if trades else 0

    print(f"  Total cerradas:  {len(trades)}")
    print(f"  Ganadoras (WIN): {wins}")
    print(f"  Perdedoras (LOSS): {losses}")
    print(f"  Win rate:        {wr:.1f}%")
    print(f"  PnL acumulado:   ${pnl_total:+.2f}")
    print()
    print(f"  {'#':>3}  {'Dir':<5}  {'Estrategia':<14}  {'PnL':>9}  {'Resultado':<10}  Motivo")
    print(f"  {'-' * 3}  {'-' * 5}  {'-' * 14}  {'-' * 9}  {'-' * 10}  {'-' * 20}")
    for t in trades:
        tid, dir_, est, ent, sal, pnl, motivo, fap, fci = t
        resultado = "WIN" if float(pnl) > 0 else "LOSS"
        icon = "[WIN] " if resultado == "WIN" else "[LOSS]"
        print(
            f"  #{tid:<3} {dir_:<5}  {(est or '-'):<14}  ${float(pnl):>+8.2f}  "
            f"{icon}  {motivo or '-'}"
        )

# ── 2. ObsidianConsultor patron_similar ───────────────────────────────────────
print()
print(SEP)
print("2. OBSIDIANCONSULTOR — patron_similar BUY/RANGO_LATERAL")
print(SEP2)

try:
    from core.obsidian_consultor import ObsidianConsultor

    c = ObsidianConsultor()
    if not c.disponible:
        print("  ObsidianConsultor no disponible (vault inactivo o no encontrado).")
    else:
        patron = c.patron_similar("BUY", "RANGO_LATERAL")
        print(f"  Operaciones encontradas: {patron['total_ops']}")
        print(f"  Ganadoras:               {patron['wins']}")
        print(f"  Perdedoras:              {patron['losses']}")
        print(f"  Win rate histórico:      {patron['win_rate'] * 100:.1f}%")
        if patron["leccion"]:
            print(f"  Última lección:          {patron['leccion'][:120]}...")
        else:
            print("  Última lección:          (sin datos)")

        # Umbral ajustado por Obsidian
        cfg_um = yaml.safe_load(Path("config.yaml").read_text())
        umbral_base = float(cfg_um.get("sistema", {}).get("confianza_minima", 0.45))
        if patron["total_ops"] >= 3:
            if patron["win_rate"] < 0.30:
                umbral_adj = round(umbral_base * 1.2, 3)
                print(f"  Ajuste umbral:           {umbral_base} -> {umbral_adj} (+20% WR bajo)")
            elif patron["win_rate"] > 0.60:
                umbral_adj = round(umbral_base * 0.9, 3)
                print(f"  Ajuste umbral:           {umbral_base} -> {umbral_adj} (-10% WR alto)")
            else:
                print(
                    f"  Ajuste umbral:           sin ajuste (WR {patron['win_rate'] * 100:.0f}% neutral)"
                )
        else:
            print("  Ajuste umbral:           sin ajuste (< 3 ops en historial)")
except Exception as exc:
    print(f"  ERROR: {exc}")

# ── 3. Notas en Operaciones/ ──────────────────────────────────────────────────
print()
print(SEP)
print("3. NOTAS EN ATLAS-KNOWLEDGE/OPERACIONES/")
print(SEP2)

try:
    cfg_obs = yaml.safe_load(Path("config.yaml").read_text())
    vault = Path(cfg_obs["obsidian"]["vault_path"])
    ops_dir = vault / "Operaciones"

    if not ops_dir.exists():
        print("  Directorio Operaciones/ no existe.")
    else:
        notas = sorted(ops_dir.glob("*.md"))
        print(f"  Total notas: {len(notas)}")
        print()
        for nota in notas:
            texto = nota.read_text(encoding="utf-8")
            # Detectar advertencia al inicio
            advertencia = ""
            if texto.startswith(">"):
                primera = texto.split("\n")[0]
                if (
                    "manual" in primera.lower()
                    or "bug" in primera.lower()
                    or "eliminada" in primera.lower()
                ):
                    advertencia = " [excluida]"
            # Detectar WIN/LOSS
            resultado = "—"
            if "**WIN**" in texto:
                resultado = "WIN  "
            elif "**LOSS**" in texto:
                resultado = "LOSS "
            print(f"  {nota.name:<38}  {resultado}{advertencia}")
except Exception as exc:
    print(f"  ERROR: {exc}")

# ── 4. Experimento trailing en config.yaml ────────────────────────────────────
print()
print(SEP)
print("4. EXPERIMENTO TRAILING STOP (config.yaml)")
print(SEP2)

try:
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    ts = cfg.get("trailing_stop", {})

    modo = ts.get("modo", "?")
    nivel_act = ts.get("nivel_actual", "?")
    niveles = ts.get("niveles_prueba", [])
    ops_req = ts.get("ops_por_nivel", "?")
    resultados = ts.get("resultados", {})

    print(f"  Modo:            {modo}")
    print(f"  Nivel actual:    {nivel_act} pts")
    print(f"  Niveles a probar:{niveles}")
    print(f"  Ops por nivel:   {ops_req}")
    print()

    ops_totales = sum(v.get("ops", 0) for v in resultados.values())
    ops_necesarias = len(niveles) * int(ops_req)
    progreso = ops_totales / ops_necesarias * 100 if ops_necesarias > 0 else 0

    print(f"  {'Nivel':<10}  {'Ops':>4}  {'PnL prom':>10}  {'% capturado':>12}")
    print(f"  {'-' * 10}  {'-' * 4}  {'-' * 10}  {'-' * 12}")
    for nivel in sorted(niveles):
        key = f"nivel_{nivel}"
        data = resultados.get(key, {})
        ops = data.get("ops", 0)
        pnl_p = data.get("pnl_promedio", 0.0)
        capt = data.get("ganancia_capturada_pct", 0.0)
        marca = " <- actual" if nivel == nivel_act else ""
        print(f"  {nivel:<10}  {ops:>4}  ${pnl_p:>+9.2f}  {capt:>11.1f}%{marca}")

    print()
    print(f"  Progreso: {ops_totales}/{ops_necesarias} ops ({progreso:.0f}%)")
    if progreso >= 100:
        print("  Estado: EXPERIMENTO COMPLETO — ver Wiki/trailing-stop-resultados.md")
    else:
        falta = ops_necesarias - ops_totales
        print(f"  Estado: en curso — faltan {falta} ops para completar todos los niveles")

except Exception as exc:
    print(f"  ERROR: {exc}")

# ── Resumen final ─────────────────────────────────────────────────────────────
print()
print(SEP)
print("RESUMEN")
print(SEP2)
try:
    print(f"  Ops válidas en DB:    {len(trades)} ({wins}W / {losses}L, WR {wr:.0f}%)")
    print(f"  PnL acumulado:        ${pnl_total:+.2f}")
    print(f"  Patrón BUY/LATERAL:   {patron['total_ops']} ops, WR {patron['win_rate'] * 100:.0f}%")
    print(f"  Notas en Obsidian:    {len(notas)}")
    print(f"  Trailing nivel:       {nivel_act} pts ({progreso:.0f}% experimento)")
except Exception:
    pass
print(SEP)

conn.close()
