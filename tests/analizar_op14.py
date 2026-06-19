"""Análisis post-mortem de la operación #14."""

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

SEP = "=" * 60
SEP2 = "-" * 60
DB = "storage/trading.db"
VAULT = Path(
    yaml.safe_load(Path("config.yaml").read_text())
    .get("obsidian", {})
    .get("vault_path", r"C:\ATLAS-Knowledge")
)

TRADE_ID = 14

conn = sqlite3.connect(DB)
cur = conn.cursor()

# ── 1. Datos completos de la operación ────────────────────────────────────────
print(SEP)
print(f"ANALISIS POST-MORTEM — OP#{TRADE_ID}")
print(SEP)

cur.execute(
    """
    SELECT id, direccion, estrategia_principal,
           precio_entrada, precio_salida, stop, take,
           pnl, motivo_cierre,
           fecha_apertura, fecha_cierre,
           razon_entrada, razon_salida, contexto_mercado
    FROM trades WHERE id=?
""",
    (TRADE_ID,),
)
row = cur.fetchone()
if not row:
    print(f"ERROR: OP#{TRADE_ID} no encontrada en la DB.")
    sys.exit(1)

(
    tid,
    direccion,
    estrategia,
    entrada,
    salida,
    stop,
    take,
    pnl,
    motivo,
    fecha_ap,
    fecha_ci,
    razon_entrada,
    razon_salida,
    ctx_json,
) = row

entrada = float(entrada or 0)
salida = float(salida or 0)
stop = float(stop or 0)
take = float(take or 0)
pnl = float(pnl or 0)
ctx = json.loads(ctx_json) if ctx_json else {}

print("\nRESUMEN")
print(SEP2)
print(f"  Direccion:       {direccion}")
print(f"  Estrategia:      {estrategia}")
print(f"  Entrada:         {entrada:,.2f}")
print(f"  Salida:          {salida:,.2f}")
print(f"  Stop Loss:       {stop:,.2f}  ({abs(entrada - stop):.1f} pts de distancia)")
print(f"  Take Profit:     {take:,.2f}  ({abs(take - entrada):.1f} pts de distancia)")
print(f"  PnL:             ${pnl:+.2f}")
print(f"  Motivo cierre:   {motivo}")
print(f"  Apertura:        {fecha_ap[:19]} UTC")
print(f"  Cierre:          {fecha_ci[:19]} UTC")

# Duración
try:
    from datetime import datetime

    fmt = "%Y-%m-%dT%H:%M:%S"
    t0 = datetime.fromisoformat(fecha_ap[:19])
    t1 = datetime.fromisoformat(fecha_ci[:19])
    mins = int((t1 - t0).total_seconds() / 60)
    print(f"  Duracion:        {mins} minutos ({mins / 60:.1f} horas)")
except Exception:
    pass

# ── 2. Outputs de agentes en el momento de la entrada ─────────────────────────
print("\nOUTPUTS DE AGENTES (momento de apertura)")
print(SEP2)

agentes = [
    "TechnicalAgent",
    "PredictionAgent",
    "RiskAgent",
    "SignalAgent",
    "RegimeAgent",
    "SessionAgent",
    "MacroAgent",
]
outputs = {}

for nombre in agentes:
    cur.execute(
        """
        SELECT output_json, timestamp FROM agent_outputs
        WHERE agent_name=? AND timestamp <= ?
        ORDER BY timestamp DESC LIMIT 1
    """,
        (nombre, fecha_ap),
    )
    r = cur.fetchone()
    if r:
        try:
            data = json.loads(r[0])
            outputs[nombre] = {"data": data, "ts": r[1][:16]}
        except Exception:
            outputs[nombre] = {"data": {}, "ts": r[1][:16]}

for nombre in agentes:
    if nombre not in outputs:
        print(f"  {nombre}: SIN DATOS")
        continue
    d = outputs[nombre]["data"]
    ts = outputs[nombre]["ts"]

    if nombre == "TechnicalAgent":
        score = d.get("score", "?")
        print(
            f"  TechnicalAgent  [{ts}]: score={score:+.3f}"
            if isinstance(score, float)
            else f"  TechnicalAgent [{ts}]: score={score}"
        )

    elif nombre == "PredictionAgent":
        prob = d.get("probabilidad_subida", "?")
        mod = d.get("modelo_activo", "?")
        print(f"  PredictionAgent [{ts}]: prob_subida={prob}  modelo_activo={mod}")

    elif nombre == "RiskAgent":
        operar = d.get("operar", "?")
        dd = d.get("drawdown_hoy", "?")
        atr = d.get("atr", "?")
        print(f"  RiskAgent       [{ts}]: operar={operar}  drawdown=${dd}  ATR={atr}")

    elif nombre == "SignalAgent":
        senal = d.get("senal", "?")
        conf = d.get("confianza", "?")
        reg = d.get("regimen_actual", "?")
        sess = d.get("momento_sesion", "?")
        umbral_usado = d.get("umbral_usado", 0.45)
        print(
            f"  SignalAgent     [{ts}]: senal={senal}  confianza={conf:.1%}  "
            f"regimen={reg}  sesion={sess}"
            if isinstance(conf, float)
            else f"  SignalAgent     [{ts}]: senal={senal}  confianza={conf}"
        )
        desglose = d.get("desglose_confianza", {})
        if desglose:
            print(
                f"    F1={desglose.get('f1_tecnico', 0):.3f} "
                f"F2={desglose.get('f2_prediccion', 0):.3f} "
                f"F3={desglose.get('f3_consenso', 0):.3f} "
                f"F4={desglose.get('f4_regimen', 0):.3f} "
                f"F5={desglose.get('f5_sesion', 0):.3f}"
            )

    elif nombre == "RegimeAgent":
        regimen = d.get("regimen", "?")
        fav = d.get("estrategias_favorecidas", [])
        desfav = d.get("estrategias_desfavorecidas", [])
        print(f"  RegimeAgent     [{ts}]: regimen={regimen}  fav={fav}  desfav={desfav}")

    elif nombre == "SessionAgent":
        momento = d.get("momento", "?")
        operar = d.get("operar", "?")
        print(f"  SessionAgent    [{ts}]: momento={momento}  operar={operar}")

    elif nombre == "MacroAgent":
        operar = d.get("operar", "?")
        razon = d.get("razon", "")
        print(f"  MacroAgent      [{ts}]: operar={operar}  {razon[:60]}")

# ── 3. Votos de estrategias en contexto_mercado ───────────────────────────────
print("\nVOTOS DE ESTRATEGIAS (al abrir)")
print(SEP2)
votos = ctx.get("votos", {})
if votos:
    for est, v in votos.items():
        sig = v.get("signal", "?")
        conf = v.get("confidence", 0)
        weight = v.get("weight", 0)
        reason = v.get("reason", "")
        print(f"  {est:<14}: {sig:<5} conf={conf:.0%}  peso={weight:.3f}")
        if reason:
            print(f"    Razon: {reason[:80]}")
else:
    print("  Sin votos registrados.")
print(f"\n  Consenso total: {ctx.get('consenso', 0)}/3")
print(f"  Confianza SignalAgent: {ctx.get('confianza', 0):.1%}")

# ── 4. Precio máximo y mínimo durante la operación ───────────────────────────
print("\nMOVIMIENTO DEL PRECIO DURANTE LA OP")
print(SEP2)

from core.atlas_profesor import ATLASProfesor

prof = ATLASProfesor()
ap_et = prof._ts_utc_a_et(fecha_ap)
ci_et = prof._ts_utc_a_et(fecha_ci)

cur.execute(
    """
    SELECT MAX(high), MIN(low), COUNT(*)
    FROM market_data
    WHERE interval='1m' AND timestamp >= ? AND timestamp <= ?
""",
    (ap_et, ci_et),
)
r = cur.fetchone()
max_high = float(r[0]) if r[0] else None
min_low = float(r[1]) if r[1] else None
n_velas = r[2]

if max_high and min_low:
    mfe = max_high - entrada if direccion == "BUY" else entrada - min_low
    mae = entrada - min_low if direccion == "BUY" else max_high - entrada
    print(f"  Velas 1m disponibles: {n_velas}")
    print(f"  Precio maximo:        {max_high:,.2f}  (MFE: +{mfe:.1f} pts)")
    print(f"  Precio minimo:        {min_low:,.2f}  (MAE: -{mae:.1f} pts)")
    print(f"  Ratio MFE/MAE:        {mfe / mae:.2f}x" if mae > 0 else "  MAE = 0")
    print(
        f"  Precio salida:        {salida:,.2f}  (stop activado a {abs(entrada - salida):.1f} pts adversos)"
    )
else:
    print("  Sin velas 1m disponibles para este rango.")
    max_high = min_low = mfe = mae = None

# ── 5. Contradicciones identificadas ─────────────────────────────────────────
print("\nCONTRADICCIONES IDENTIFICADAS")
print(SEP2)

contradicciones = []
advertencias = []

# VWAP = NaN
if "VWAP" in votos and "nan" in str(votos["VWAP"].get("reason", "")).lower():
    contradicciones.append(
        "VWAP devolvio z=NaN — el VWAP diario no se pudo calcular "
        "(posiblemente volumen=0 o inicio de sesion). Feature dist_vwap invalida."
    )

# ORB fuera de ventana
if "ORB" in votos and "fuera de ventana" in str(votos["ORB"].get("reason", "")).lower():
    hora_str = votos["ORB"]["reason"].split("(")[-1].rstrip(")")
    contradicciones.append(
        f"ORB activo como estrategia_principal pero estaba FUERA DE VENTANA ({hora_str}). "
        f"La estrategia no puede generar senales validas en ese horario."
    )

# Consensus 0 pero ATLAS entró
if ctx.get("consenso", 0) == 0:
    contradicciones.append(
        "Consenso de estrategias = 0/3 (todas votaron HOLD). "
        "La entrada se basó solo en score tecnico y LSTM, sin confirmacion de estrategias."
    )

# Horario tardío
sess_out = outputs.get("SessionAgent", {}).get("data", {})
momento_sesion = sess_out.get("momento", "")
if momento_sesion in ("CIERRE", "ALMUERZO_NY"):
    contradicciones.append(
        f"SessionAgent indica momento={momento_sesion}. "
        "Segun las reglas de ATLAS no se deberia operar en este horario."
    )
elif momento_sesion == "":
    # Check from signal agent
    sig_data = outputs.get("SignalAgent", {}).get("data", {})
    momento_sesion = sig_data.get("momento_sesion", "")
    if momento_sesion in ("CIERRE", "ALMUERZO_NY"):
        contradicciones.append(
            f"Momento de sesion = {momento_sesion}. "
            "Horario no favorable para operar segun historial."
        )

# Score técnico vs resultado
tech_data = outputs.get("TechnicalAgent", {}).get("data", {})
score_tec = float(tech_data.get("score", 0))
pred_data = outputs.get("PredictionAgent", {}).get("data", {})
prob_subida = float(pred_data.get("probabilidad_subida", 0.5))

if score_tec > 0 and pnl < 0 and direccion == "BUY":
    advertencias.append(
        f"Score tecnico era positivo (+{score_tec:.2f}) y se entro BUY, "
        f"pero el resultado fue LOSS. El score tecnico no garantizo la direccion."
    )

if prob_subida < 0.52 and direccion == "BUY":
    advertencias.append(
        f"LSTM con prob_subida={prob_subida:.1%} — muy cerca de 50%, "
        f"sin conviction real sobre la direccion."
    )

if contradicciones:
    for i, c in enumerate(contradicciones, 1):
        print(f"  [{i}] CONTRADICCION: {c}")
else:
    print("  Sin contradicciones criticas detectadas.")

if advertencias:
    print()
    for i, a in enumerate(advertencias, 1):
        print(f"  [{i}] ADVERTENCIA: {a}")

# ── 6. Lección y recomendación ────────────────────────────────────────────────
print("\nLECCION Y RECOMENDACION")
print(SEP2)

lecciones = []

if any("NaN" in c for c in contradicciones):
    lecciones.append(
        "VWAP NaN indica que la feature dist_vwap fue invalida en esta op. "
        "Agregar validacion: si VWAP=NaN, la feature debe ser 0 o la op bloqueada."
    )

if any("fuera de ventana" in c.lower() for c in contradicciones):
    lecciones.append(
        "ORB no deberia ser estrategia_principal si esta fuera de su ventana horaria. "
        "Revisar como se asigna estrategia_principal cuando todas las estrategias votan HOLD."
    )

if any("consenso" in c.lower() for c in contradicciones):
    lecciones.append(
        "Consenso 0/3 es una senal de alerta. "
        "Considerar requerir al menos 1 estrategia con signal != HOLD "
        "como condicion adicional para abrir."
    )

if not lecciones:
    lecciones.append(
        "La operacion siguio las reglas. El mercado se movio en contra sin senales previas claras."
    )

for l in lecciones:
    print(f"  > {l}")

# ── 7. Generar nota en Obsidian ───────────────────────────────────────────────
print("\nGENERANDO NOTA EN OBSIDIAN...")
print(SEP2)

lecciones_dir = VAULT / "Lecciones"
lecciones_dir.mkdir(exist_ok=True)
ruta_nota = lecciones_dir / "analisis-op14.md"

c_str = (
    "\n".join(f"- {c}" for c in contradicciones)
    if contradicciones
    else "- Sin contradicciones criticas"
)
a_str = (
    "\n".join(f"- {a}" for a in advertencias) if advertencias else "- Sin advertencias adicionales"
)
l_str = "\n".join(f"- {l}" for l in lecciones)

mfe_str = f"+{mfe:.1f} pts" if mfe is not None else "sin datos"
mae_str = f"-{mae:.1f} pts" if mae is not None else "sin datos"

nota = (
    f"""# Analisis Post-Mortem — OP#{TRADE_ID}

> Generado automaticamente por tests/analizar_op14.py

## Resumen

| Campo | Valor |
|-------|-------|
| Direccion | {direccion} |
| Estrategia | {estrategia} |
| Entrada | {entrada:,.2f} |
| Salida | {salida:,.2f} |
| Stop | {stop:,.2f} ({abs(entrada - stop):.1f} pts) |
| Take | {take:,.2f} ({abs(take - entrada):.1f} pts) |
| PnL | **${pnl:+.2f}** |
| Motivo cierre | {motivo} |
| Apertura | {fecha_ap[:19]} UTC |
| Cierre | {fecha_ci[:19]} UTC |

## Razon de entrada

{razon_entrada or "No registrada"}

## Votos de estrategias al abrir

| Estrategia | Senal | Confianza | Razon |
|------------|-------|-----------|-------|
"""
    + "\n".join(
        f"| {est} | {v.get('signal', '?')} | {v.get('confidence', 0):.0%} | {v.get('reason', '')[:60]} |"
        for est, v in votos.items()
    )
    + f"""

Consenso: {ctx.get("consenso", 0)}/3 | Confianza total: {ctx.get("confianza", 0):.1%}

## Movimiento del precio

| Metrica | Valor |
|---------|-------|
| Maximo favorable (MFE) | {mfe_str} |
| Maximo adverso (MAE) | {mae_str} |
| Precio salida | {salida:,.2f} ({abs(entrada - salida):.1f} pts adversos) |

## Contradicciones identificadas

{c_str}

## Advertencias

{a_str}

## Leccion aprendida

{l_str}

## Tags

#OP{TRADE_ID} #{direccion} #LOSS #{estrategia} #post-mortem

## Conexiones

[[Operaciones/{fecha_ap[:10]}-OP0{TRADE_ID}-{direccion}]]
[[Wiki/reglas-trading-atlas]]
"""
)

ruta_nota.write_text(nota, encoding="utf-8")
print(f"  Nota guardada: {ruta_nota}")

# ── Resumen final ─────────────────────────────────────────────────────────────
print(f"\n{SEP}")
print("RESUMEN EJECUTIVO")
print(SEP2)
print(f"  OP#{TRADE_ID} {direccion} {estrategia}: ${pnl:+.2f} ({motivo})")
print(f"  MFE: {mfe_str}  MAE: {mae_str}")
print(f"  Contradicciones: {len(contradicciones)} | Advertencias: {len(advertencias)}")
print(f"  Causa principal: {contradicciones[0][:80] if contradicciones else 'Sin causa clara'}")
print(SEP)

conn.close()
