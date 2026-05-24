import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from data.yfinance_loader import cargar_dataframe
from data.db import connect
from agents.technical_agent import TechnicalAgent
from agents.risk_agent import RiskAgent


def main():
    sep = "=" * 60

    print(sep)
    print("TEST AGENTES — Fase 2")
    print(sep)

    # 1. Cargar datos
    df = cargar_dataframe(200)
    print(f"\n[1] DataFrame cargado: {len(df)} velas\n")

    # 2. TechnicalAgent
    print("--- TechnicalAgent ---")
    tech = TechnicalAgent()
    result_tech = tech.analizar(df)
    for k, v in result_tech.items():
        print(f"  {k:20s}: {v}")

    # 3. RiskAgent
    print("\n--- RiskAgent ---")
    risk = RiskAgent()
    result_risk = risk.analizar(df)
    for k, v in result_risk.items():
        print(f"  {k:20s}: {v}")

    # 4. Verificar outputs en SQLite
    print("\n--- Verificación SQLite (últimos 5 outputs) ---")
    with connect() as conn:
        rows = conn.execute(
            "SELECT agent_name, timestamp, confidence "
            "FROM agent_outputs ORDER BY timestamp DESC LIMIT 5"
        ).fetchall()
    for row in rows:
        print(f"  {row[0]:20s} | {row[1]} | conf: {row[2]:.4f}")

    # Confirmar que ambos agentes guardaron
    nombres = {r[0] for r in rows}
    for agente in ("TechnicalAgent", "RiskAgent"):
        estado = "OK" if agente in nombres else "FALTA"
        print(f"  {agente}: {estado}")

    print(f"\n{sep}")
    print("Test completado exitosamente.")
    print(sep)


if __name__ == "__main__":
    main()
