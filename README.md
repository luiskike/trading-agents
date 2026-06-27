# Trading Agents — Sistema Multi-Agente NQ

Sistema multi-agente de IA para **entrenar a un trader humano** a operar el Nasdaq 100
(NQ/MNQ): contexto de mercado en vivo, coaching socrático y validación honesta de ideas.

> **🎯 RUMBO ACTUAL: ENTRENAR AL HUMANO (Profesor + harness).** Ver el documento
> canónico de dirección: [`docs/rumbo.md`](docs/rumbo.md).
>
> ATLAS es tu **sistema de entrenamiento honesto** para volverte buen trader de NQ.
> Cara visible = el **Profesor en tiempo real** (enseña contexto y razonamiento,
> **nunca predice dirección**). Columna de validación = el **harness honesto** (IC,
> deciles neto, Deflated Sharpe, permutación, bootstrap, costos). Carril lento =
> investigación de edge propio.
>
> **Auto-trading DORMIDO.** La investigación 2026-06-17 probó con rigor que las
> señales direccionales sobre OHLCV **no tienen edge tradeable** (6 backtests, PF
> ~1.0). Por eso ATLAS **no auto-opera para ganar dinero** ni va hacia cuenta
> fondeada por ahora: el plan Apex ([`docs/roadmap_apex.md`](docs/roadmap_apex.md))
> queda como objetivo de diseño dormido, a reactivar **solo** si una idea pasa el
> harness. El motor corre en simulado para dar **contexto vivo al Profesor**, no
> para entrenar un modelo direccional.
