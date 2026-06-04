# Plan de Integración IB Paper Trading — ATLAS

## Estado actual
- `broker.tipo`: `simulado` (default)
- Precio: yfinance (`yf_download_seguro`)
- Órdenes: SQLite únicamente
- `ib_insync`: **NO instalado** aún

## Resumen de cambios necesarios

### Archivos a crear
- `core/ib_connector.py` — clase IBConnector (ver Wiki/ib-api-plan.md)

### Archivos a modificar
| Archivo | Cambio |
|---------|--------|
| `config.yaml` | Agregar sección `broker:` |
| `core/background_engine.py` | IBConnector en `__init__`, precio con fallback, órdenes reales |

### Archivos sin cambio
- `data/db.py`, `data/yfinance_loader.py` — siguen igual (yfinance como fallback)
- `agents/` — ningún agente cambia
- `training/` — sin cambios

## Instalación rápida

```bash
venv\Scripts\pip.exe install ib_insync
```

## Puntos de integración en background_engine.py

| Línea actual | Qué hace | Qué añadir con IB |
|---|---|---|
| L121 | `yf_download_seguro` para velas 1h | IB `barras_historicas()` como primario |
| L155 | `yf_download_seguro` para precio 1m | IB `precio_actual()` como primario |
| L166 | `precio_actual = float(...)` | Usar precio IB si disponible |
| L382 | `INSERT INTO trades` | Añadir `colocar_orden_mercado()` después |
| L603 | `cerrar_trade_autonomo()` | Añadir `cerrar_posicion()` después |

## Config.yaml a agregar

```yaml
broker:
  tipo: simulado        # simulado | ib_paper | ib_real
  host: 127.0.0.1
  puerto: 4002
  client_id: 1
  contrato: MNQ
  cuenta: ""
```

## Test mínimo antes de activar

```python
# Ejecutar con IB Gateway abierto en puerto 4002
from core.ib_connector import IBConnector
ib = IBConnector()
assert ib.conectar(), "No conectó"
p = ib.precio_actual()
assert p and p > 10000, f"Precio inválido: {p}"
print(f"OK — NQ precio: {p:,.2f}")
ib.desconectar()
```

## Plan detallado completo
Ver `C:\ATLAS-Knowledge\Wiki\ib-api-plan.md`
