# Fix: Databento datos historicos NQ

## Objetivo
Descargar datos historicos de alta calidad del NQ
para reentrenar el LSTM con datos CME reales.

## Tarea 1 - Instalar libreria
pip install databento

## Tarea 2 - Crear script
Crear tools/descargar_datos_databento.py que:

1. Lea la API key desde .env:
   DATABENTO_API_KEY=tu_key_aqui

2. Descargue velas 1 minuto del NQ:
   dataset: GLBX.MDP3
   symbol: NQ.c.0 (contrato continuo)
   schema: ohlcv-1m
   start: 2024-01-01
   end: 2024-12-31

3. Convierta a DataFrame con columnas:
   timestamp, open, high, low, close, volume

4. Guarde en storage/nq_databento_2024.csv

5. Muestre cuantas filas descargo y el costo
   estimado en creditos usados.

## Tarea 3 - Agregar API key
Agregar DATABENTO_API_KEY al archivo .env
(crearlo si no existe)

## Tarea 4 - Commit
feat: descarga datos historicos NQ via Databento
