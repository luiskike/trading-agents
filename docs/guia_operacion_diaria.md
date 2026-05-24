# Guía de Operación Diaria — Trading Agents NQ

## Antes de operar (15 minutos antes)

1. Activar venv y correr: `streamlit run app.py`
2. Abrir Tradovate en otra ventana con MNQM6
3. Verificar en el dashboard que los 4 agentes están activos
4. Revisar métricas del día anterior en pestaña Métricas
5. Confirmar capital y límites de riesgo en el sidebar

## Durante la sesión

1. Observar los 4 paneles del dashboard
2. Solo considerar entrar cuando SignalAgent dice BUY o SELL con confianza mayor a 60%
3. Verificar que RiskAgent.operar sea True antes de entrar
4. Antes de ejecutar en Tradovate: registrar la operación en la pestaña Operaciones del dashboard
5. Ejecutar en Tradovate con el mismo stop y take sugeridos
6. Al cerrar en Tradovate: cerrar también en el dashboard

## Reglas de disciplina (no negociables)

- Nunca operar si RiskAgent.operar es False
- Nunca mover el stop loss una vez puesto
- Máximo 3 operaciones por día
- Si pierdes 2 seguidas: parar por el día
- Registrar TODAS las operaciones, incluso las perdedoras

## Al cerrar la sesión

1. Cerrar todas las operaciones abiertas en Tradovate
2. Verificar que están cerradas también en el dashboard
3. Revisar métricas del día: win rate, PnL
4. Dar feedback en el chat si alguna señal fue muy mala
