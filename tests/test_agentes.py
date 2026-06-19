import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from agents.prediction_agent import PredictionAgent
from agents.risk_agent import RiskAgent
from agents.signal_agent import SignalAgent
from agents.technical_agent import TechnicalAgent
from data.db import connect
from data.yfinance_loader import cargar_dataframe

SEP = "=" * 60
SEP2 = "-" * 60


def imprimir_resultado(nombre, resultado):
    print(f"\n{SEP2}")
    print(f"  {nombre}")
    print(SEP2)
    for k, v in resultado.items():
        print(f"  {k:22s}: {v}")


def main():
    print(SEP)
    print("  TEST PIPELINE COMPLETO — Fase 3")
    print(SEP)

    # ── Cargar datos horarios (400 filas: 200 warm-up z-score + 200 ventanas LSTM) ──
    df = cargar_dataframe(400, interval="1h")
    print(f"\n[Datos] {len(df)} velas 1h cargadas desde SQLite")

    # ── 1. TechnicalAgent ────────────────────────────────────────────────
    tech = TechnicalAgent()
    res_tech = tech.analizar(df)
    imprimir_resultado("TechnicalAgent", res_tech)

    # ── 2. PredictionAgent (LSTM) ────────────────────────────────────────
    pred = PredictionAgent()
    res_pred = pred.analizar(df)
    imprimir_resultado("PredictionAgent", res_pred)

    # ── 3. RiskAgent ─────────────────────────────────────────────────────
    risk = RiskAgent()
    res_risk = risk.analizar(df)
    imprimir_resultado("RiskAgent", res_risk)

    # ── 4. SignalAgent — combinacion final ───────────────────────────────
    signal = SignalAgent()
    res_signal = signal.analizar()
    imprimir_resultado("SignalAgent (señal final)", res_signal)

    # ── 5. Verificar outputs en SQLite ───────────────────────────────────
    print(f"\n{SEP2}")
    print("  Verificacion SQLite — ultimos 6 outputs")
    print(SEP2)
    with connect() as conn:
        rows = conn.execute(
            "SELECT agent_name, timestamp, confidence "
            "FROM agent_outputs ORDER BY timestamp DESC LIMIT 6"
        ).fetchall()
    for row in rows:
        print(f"  {row[0]:22s} | {row[1][:19]} | conf: {row[2]:.4f}")

    agentes_esperados = {"TechnicalAgent", "PredictionAgent", "RiskAgent", "SignalAgent"}
    encontrados = {r[0] for r in rows}
    faltantes = agentes_esperados - encontrados
    if faltantes:
        print(f"\n  ADVERTENCIA: faltan outputs de {faltantes}")
    else:
        print("\n  Todos los agentes guardaron outputs correctamente.")

    # ── Resumen del pipeline ─────────────────────────────────────────────
    print(f"\n{SEP}")
    print("  RESUMEN DEL PIPELINE")
    print(SEP)
    print(
        f"  TechnicalAgent  score    : {res_tech['score']:+.4f}  "
        f"({res_tech['explicacion'].split('.')[0]})"
    )
    print(
        f"  PredictionAgent prob     : {res_pred['probabilidad_subida']:.4f}  "
        f"dir={res_pred['direccion_esperada']}"
    )
    print(
        f"  RiskAgent       operar   : {res_risk['operar']}  "
        f"ATR={res_risk['atr']:.1f}  stop={res_risk['stop_loss']:.2f}"
    )
    print(
        f"  SignalAgent     SENAL    : *** {res_signal['senal']} ***  "
        f"confianza={res_signal['confianza']:.4f}"
    )
    print(f"\n  {res_signal['explicacion']}")
    print(SEP)


if __name__ == "__main__":
    main()
