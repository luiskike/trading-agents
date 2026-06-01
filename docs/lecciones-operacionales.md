# Lecciones — Semana 1 de operaciones reales
# 29-30 Mayo 2026

## Operaciones de la semana
- OP6 SELL perdida. Mercado alcista fuerte
- OP7 SELL cerrada manual. Señal contraria detectada  
- OP8 BUY abierta overnight. Llego a +$296

## Lecciones aprendidas

1. No entrar en SELL cuando score tecnico > 0.3
   Fix implementado en signal_agent.py

2. Cerrar automaticamente cuando señal cambia 3 ciclos
   Fix implementado en background_engine.py

3. El trailing stop es necesario desde el primer dia
   Implementado. Activar cuando ganancia >= 100 pts

4. Take profit de 360 pts puede ser muy amplio
   Revisar despues de 20 operaciones

5. El NQ tiene movimientos fuertes en apertura
   que pueden ir contra posiciones abiertas overnight

## Que mejoro esta semana
- Obsidian conectado y generando feedback automatico
- ATLASProfesor documenta cada operacion
- Filtro de direccion implementado
- Trailing stop activo
- Aviso de operacion abierta al arrancar
- PnL flotante visible en terminal cada minuto

## Para la proxima semana
- Esperar cierre de OP8
- Analizar reporte semanal del domingo
- Evaluar si ajustar parametros ATR
