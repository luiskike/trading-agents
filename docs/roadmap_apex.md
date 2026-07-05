# Roadmap: adecuación a cuenta fondeada (Apex u otra)

> **🚧 GATEADO (2026-07-02, antes "dormido").** Con la fusión de rumbo
> ([`docs/rumbo.md`](rumbo.md), que **manda sobre este documento**) el motor volvió
> a operar en **IB paper** como "alumno máquina" y la cuenta fondeada vuelve a ser
> objetivo perseguible — pero **gateado**: este plan se ejecuta en cuanto un edge
> (del humano o del motor) pase las 3 compuertas del harness. La investigación
> 2026-06-17 probó que no hay edge direccional base en OHLCV, así que hasta ese
> momento no se paga ninguna evaluación ni se arriesga dinero real.
>
> Documento vivo (congelado). Última actualización de contenido: 2026-06-16.
> Decisión estratégica + plan por fases para pasar de **recopilación de datos**
> a operar una cuenta fondeada sin violar reglas.

---

## 0. Dónde estamos hoy (etapa: RECOPILACIÓN DE DATOS)

- **Modo:** `aprendizaje` (simulado, `simulado=1`), 1 contrato MNQ, datos yfinance/IB.
- **Objetivo actual:** acumular operaciones **etiquetadas** (régimen, contexto,
  post-mortem, contrafactuales) para entrenar el modelo y descubrir el edge.
  **No** se busca aún maximizar win rate.
- **Estado del edge:** no probado. PF histórico ~1.0 (backtest 8 años) a ~1.24
  (trailing ATR en backtest). Insuficiente para arriesgar dinero.
- **Conclusión:** **todavía NO conviene pagar una evaluación Apex.** Apex es el
  *objetivo de diseño*, no el siguiente paso inmediato.

---

## 1. Reglas Apex 2026 (referencia)

| Cuenta | Trailing drawdown | Meta evaluación | Máx. contratos | DLL (sólo EOD) |
|--------|------|------|------|------|
| $25K  | $1,000 | $1,500 | 4  | $500   |
| $50K  | $2,000 | $3,000 | 6  | $1,000 |
| $100K | $3,000 | $6,000 | 8  | $1,500 |
| $150K | $4,000 | $9,000 | 12 | $2,000 |

Reglas que más nos afectan:

1. **Drawdown trailing intradía** sobre PnL **no realizado** (sigue el pico de
   equity en tiempo real). Variante **EOD**: recalcula el umbral sólo al cierre
   de sesión → tolera swings intradía.
2. **Prohibido overnight.** Todo plano y órdenes canceladas antes de 4:59 PM ET.
3. **Regla de consistencia:** ningún día puede ser >50% del profit total desde
   el último payout (en cuenta PA).
4. **Half-size:** sólo medio máximo de contratos hasta alcanzar el *safety net*.
5. **News trading** permitido con estrategia normal; prohibidas órdenes opuestas
   alrededor de la noticia.

Un MNQ cuenta como ~1/10 de contrato NQ para los límites → operar 1 MNQ es
ultra-conservador en ese eje (bien).

---

## 2. Dónde ATLAS choca con Apex hoy

| # | Choque | Evidencia en el código/datos | Gravedad en fondeo |
|---|--------|------------------------------|--------------------|
| 1 | **Mantiene overnight / fin de semana** | `config.yaml` modo `aprendizaje` `overnight: true`; OP#76 y OP#77 abiertas >15h y a través del finde | **Crítica** — violación inmediata |
| 2 | **Deja correr posiciones muy en contra** confiando en reconciliación | `background_engine.py` reconciliación al arranque; OP#77 con -$708 flotante | **Crítica** — el trailing intradía castiga el flotante aunque luego "recupere" |
| 3 | **Gaps de monitoreo** (motor caído ~15h) | Reconciliación post-reinicio cierra al nivel teórico | **Crítica** — un gap = stop cruzado/overnight sin gestionar = cuenta perdida |
| 4 | **Windfalls de un día** | OP#76 +$2,210 (windfall por hueco de monitoreo) | **Alta** — rompe regla de consistencia (>50%) → bloquea payout |
| 5 | **Drawdown configurado al 10%** | `config.yaml` `max_drawdown_dia: 0.1` (modo aprendizaje) | **Media** — muy laxo vs Apex; OK en simulado |
| 6 | **Sin tope de equity trailing en tiempo real** | no hay tracker de pico de equity flotante | **Media** — necesario para simular Apex fielmente |

Modos `transicion` y `real` ya tienen `overnight: false` y `horario_fin 14:45`
— buena base —, pero **lo que corre en producción es `aprendizaje`**, que no
respeta nada de esto.

---

## 3. La decisión estratégica: ¿adaptar ATLAS o elegir otra firma?

La arquitectura de ATLAS es **swing/overnight con cierre por reconciliación**.
Apex y Topstep son **intradía estricto + drawdown trailing intradía + flat al
cierre**. Son dos filosofías opuestas. Dos caminos:

### Vía A — Adaptar ATLAS para encajar en Apex/Topstep
Convertirlo en un sistema **intradía puro**:
- Flat forzado antes de 16:55 ET (sin overnight).
- Tracker de drawdown trailing sobre equity flotante + auto-flatten por DLL.
- Cierre garantizado en **tiempo real** (eliminar la dependencia de la
  reconciliación post-reinicio como mecanismo de cierre).

**Pros:** Apex es la firma más barata/popular, con escalado claro y payouts
frecuentes. **Contras:** trabajo de ingeniería no trivial y, sobre todo, hay que
**revalidar que el edge sobrevive** al recorte intradía (cerrar ganadores que
hoy corren overnight puede matar la expectativa del trailing ATR, que en
backtest es justo lo que daba PF 1.24).

### Vía B — Elegir una firma que encaje con ATLAS como está
Buscar firma con **drawdown EOD** (tolera swings) y que **permita overnight**:
- **Apex y Topstep NO permiten overnight** → descartadas para esta vía.
- **MyFundedFutures**, **Tradeify** y **Take Profit Trader** ofrecen drawdown
  **EOD** y, según el plan, **mantener overnight** (verificar plan exacto y
  swing/news antes de comprar).

**Pros:** conserva el diseño actual; mínima reingeniería; el drawdown EOD perdona
los `-$708` flotantes de la OP#77. **Contras:** suelen ser algo más caros o con
reglas propias (verificar consistencia, comisiones, días mínimos).

### Recomendación
**Vía B como objetivo principal, con las correcciones de la Vía A que son buenas
en cualquier caso.** Razones:

1. El edge actual (trailing ATR, dejar correr ganadores) **depende de mantener
   posiciones**; forzarlo a intradía puro (Vía A) puede destruir justo lo que lo
   hace rentable. Cambiar la firma para que se acomode a ATLAS preserva el edge.
2. El drawdown **EOD** neutraliza el choque #2 (flotante en contra), que es el
   más difícil de resolver en código sin cambiar la estrategia.
3. Aun en la Vía B hay que arreglar **#3 (gaps de monitoreo)** y **#4
   (consistencia)** — son buenos en ambos caminos.

> En una frase: **es mejor elegir la cuenta fondeada que se acomode a ATLAS
> (firma con drawdown EOD + overnight permitido) que mutilar ATLAS para entrar a
> Apex** — *salvo* que la validación de la Fase 2 demuestre que el edge se
> sostiene en intradía puro, en cuyo caso Apex ($50K) es la opción más barata.

### 3.1 Planes consultados — cuentas $50K (2026-06-16)

| Firma / plan | Precio $50K | Drawdown | Max loss | Meta | DLL | Consistencia | Overnight | News |
|---|---|---|---|---|---|---|---|---|
| **Tradeify Select** | ~$99 único | **EOD trailing** (vigilado intradía) | $2,000 | $3,000 | Ninguno | Ninguna | Sí (intra-sesión) | Permitido |
| **Tradeify Lightning** | ~$295 único | EOD trailing | $2,000 | $3,000 (P1) | $1,250 | 20→25→30% | Sí | Permitido |
| **MFFU Core/Pro** | ~$77/mes | EOD trailing 3% | ~$2,000 | $3,000 | Core no / Pro $700 | Core 40% | Permitido* | Flat ±2min Tier-1 |
| **TPT (Test)** | ~$150/mes | EOD trailing | ~$2,500 | ~$3,000 | Ninguno | — | **NO** (flat al cierre; PRO = intradía) | — |
| **Apex** (ref.) | promo | **Intradía trailing** | $2,000 | $3,000 | $1,000 | 50% (PA) | **NO** | Permitido |

> \* MFFU: una "regla del 2% price limit" podría bloquear NQ overnight según
> algunas fuentes — **verificar directo con soporte** antes de comprar.

**Aclaración crítica sobre "overnight":** en TODAS estas firmas el día de sesión
es ~6PM–5PM ET y exigen **flat antes de las 4:59PM ET cada día y antes del fin de
semana**. "Overnight permitido" = mantener a través de la **sesión nocturna
Globex** (abrir 8PM, cerrar a la mañana siguiente) — cubre el caso OP#77. Lo que
**NO permite ninguna firma** es mantener todo el fin de semana sin vigilar (caso
OP#76). Por eso la guardia de flat diario + flat de fin de semana es obligatoria
sea cual sea la firma.

**Recomendación concreta:** **Tradeify Select $50K** = mejor encaje (EOD trailing,
sin DLL, sin consistencia, news OK, pago único ~$99). Si se quiere saltar la
evaluación: **Tradeify Lightning**. Alternativa: **MFFU Core**. **TPT descartada**
(funded usa intradía trailing + Test sin overnight). **Apex** solo si ATLAS pasa a
intradía puro.

### 3.2 Decisión de estructura (criterio: lo más seguro y sensato, no lo de menos trabajo)

Cuando el criterio es **seguridad y sensatez** (no minimizar trabajo), la decisión
de **cómo estructurar el proyecto** cambia: **construir ATLAS para el denominador
común más estricto = intradía puro (flat al cierre + drawdown intradía, estilo
Apex)**, aunque el objetivo de firma siga siendo EOD (Tradeify). Razones:

1. **Portabilidad/no lock-in:** si ATLAS cumple las reglas estrictas (Apex),
   cumple en TODAS las firmas. Al revés no.
2. **Seguridad real:** mantener NQ overnight expone a *gap risk* (el precio salta
   y atraviesa el stop sin ejecutar) — fue el origen de OP#76/OP#77. Estar plano
   al cierre elimina esa clase de riesgo.
3. **Menos superficie de bugs:** sin posiciones vivas sin vigilar desaparecen los
   problemas de motor caído / reconciliación / espejo IB desincronizado.
4. **Validación limpia:** cada operación nace y muere en una sesión.

**Plan resultante:** construir para intradía puro AHORA (es no-regret) y en la
Fase 2 medir si el edge sobrevive sin overnight. Si sobrevive → fondear donde sea
(Apex = más barato). Si la data demuestra que el edge *necesita* overnight →
recién ahí caer a Tradeify (EOD). El default seguro es el estricto.

---

## 4. Plan por fases (con compuertas de avance)

Cada fase tiene una **compuerta**: no se pasa a la siguiente sin cumplirla.

### Fase 0 — Higiene de datos *(en curso)*
- [x] Arreglar display que mostraba trades cerrados como abiertos (OP#77).
- [x] PnL flotante respeta stop/take ya cruzado.
- [ ] Garantizar que el motor **no se cae** (estabilizar IB/reinicios) para que
      el cierre en tiempo real sea fiable, no reconciliado.
- [ ] Aceptar el disclaimer de paper en IB Gateway para datos IB estables.
- **Compuerta:** ≥2 semanas sin gaps de monitoreo > 5 min en horario de mercado.

### Fase 1 — Medir bajo reglas tipo-fondeada (sigue simulado)
- [x] **Tracker de riesgo Apex en MODO SOMBRA** (2026-06-16): `apex_shadow_*` en
      `data/db.py` recalcula la curva de equity $50K, registra por operación el
      trailing drawdown y daily loss (tabla `apex_shadow_trades` + sección en la
      nota Obsidian de cada op + log `APEX_SHADOW`). No impone nada. Config
      `apex_shadow`.
- [x] **Trailing INTRADÍA con MFE/MAE** (2026-06-16): el pico incluye la ganancia
      no realizada (MFE) y el umbral se compara contra la pérdida no realizada
      (MAE); MFE/MAE de ops con slippage anómalo se acotan al bracket. Hallazgo:
      con el método realista el trailing pasa de 0 a **1 breach** (OP#55 por $37)
      + 1 breach DLL (OP#34) en 69 ops.
- [x] **Monitor de consistencia** (2026-06-16): la sombra calcula el % del profit
      total que aporta el mejor día (regla payout Apex >30%). Hallazgo: mejor día
      = 109% del profit total (4 días violan) → profit demasiado concentrado.
- [ ] Cambiar producción a modo `transicion` (sin overnight, flat 14:45,
      drawdown 5%).
- [ ] Añadir el auto-flatten por DLL/drawdown cuando se pase a imponer (Fase 4).
- [ ] Marcar/excluir windfalls y medir **expectativa limpia** por estrategia y
      por régimen.
- **Compuerta:** ≥150–200 operaciones bajo estas reglas con **PF ≥ 1.2** y
      drawdown trailing simulado que **nunca** rompe el umbral del tamaño de
      cuenta objetivo.

### Fase 2 — Decidir vía A vs B con datos reales
- [ ] Comparar expectativa **con overnight (EOD)** vs **intradía puro (Apex)**
      usando los datos de la Fase 1.
- [ ] Si intradía puro mantiene PF ≥ 1.2 → **Vía A (Apex $50K)**.
- [ ] Si sólo funciona conservando overnight → **Vía B (MFFU/Tradeify/TPT, EOD)**.
- **Compuerta:** decisión documentada aquí + firma elegida con sus reglas
      transcritas a `apex_reglas`/`fondeo_reglas` en `config.yaml`.

### Fase 3 — Evaluación (capital de la firma, no propio)
- [ ] Configurar `modo_actual: real` con las reglas exactas de la firma elegida.
- [ ] Half-size hasta safety net; 1–2 contratos MNQ máximo al inicio.
- [ ] Telegram con alerta de **proximidad al drawdown/DLL** (no sólo al cierre).
- **Compuerta:** pasar la evaluación sin violar ninguna regla.

### Fase 4 — Cuenta PA (performance) y payouts
- [ ] Respetar regla de consistencia (limitar tamaño en días buenos).
- [ ] Escalado de contratos por tiers.
- **Compuerta:** primer payout + sistema estable 1 mes.

---

## 5. Cambios concretos de código pendientes (backlog técnico)

1. ~~**Guardia horaria de flat**~~ ✅ **IMPLEMENTADO 2026-06-16**
   (`core/background_engine.py`: `_estado_flat()` / `cerrar_todo_por_flat()`,
   config `flat_guard`). Cierra todo y bloquea entradas antes del cierre diario y
   del fin de semana, con resolución de 20s vía `check_stops_basico` (sobrevive
   reinicios; DST-aware con `ZoneInfo`). Flat de **fin de semana siempre activo**;
   flat **diario** automático cuando el modo tiene `overnight: false` (o
   `flat_guard.flat_diario: true`). En `aprendizaje` el diario queda OFF para no
   cortar la recopilación intradía-overnight.
2. **Tracker de equity trailing intradía** — pico de equity flotante + umbral de
   fallo; persistido en DB para sobrevivir reinicios.
3. **Auto-flatten por DLL/drawdown** — liquidar y pausar la sesión al tocar el
   límite.
4. **Eliminar reconciliación como mecanismo de cierre** — debe ser red de
   seguridad de último recurso, no la vía normal. Requiere motor que no se cae.
5. **Limitador de consistencia** — avisar/limitar tamaño cuando el día va camino
   de superar el 50% del profit acumulado.
6. **Bloque `fondeo_reglas` en `config.yaml`** — parametrizar por firma
   (trailing vs EOD, overnight sí/no, DLL, contratos, half-size).

---

## Fuentes
- Apex Trader Funding — reglas 2026: https://tradetanto.com/learn/apex-trader-funding-rules-what-you-need-to-know
- Apex 4.0 review: https://pipback.com/blogs/apex-trader-funding-2026-review/
- Apex review (payouts/scaling): https://livestreamtrading.com/apex-funded-trader-review/
