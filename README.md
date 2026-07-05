# Trading Agents — Sistema Multi-Agente NQ

Sistema multi-agente de IA que **entrena a dos traders a la vez** sobre el Nasdaq 100
(NQ/MNQ): a un humano (coaching de contexto y proceso) y a sí mismo (motor autónomo en
IB paper), con un mismo harness de validación honesta por delante del dinero real.

> **🎯 RUMBO ACTUAL: FUSIÓN (2026-07-02) — un profesor, un harness, dos alumnos.**
> Ver el documento canónico de dirección: [`docs/rumbo.md`](docs/rumbo.md).
>
> - **Carril humano:** el **Profesor en tiempo real** te enseña contexto y
>   razonamiento (**nunca predice dirección**), juzga tu proceso, mide tu progreso
>   por habilidad y valida tus intuiciones con el harness (`valida mi idea`,
>   setups ORB y VWAP).
> - **Carril máquina:** el motor autónomo opera en **IB paper** (cuenta DU1234567,
>   $0 reales), sus decisiones las evalúa el MISMO Profesor (`autor=atlas`) y sus
>   patrones descubiertos pasan por el MISMO harness.
> - **Compuerta compartida:** la investigación 2026-06-17 probó que las señales
>   direccionales OHLCV **no tienen edge tradeable** (PF ~1.0), así que **nada
>   asciende a dinero real / cuenta fondeada** ([`docs/roadmap_apex.md`](docs/roadmap_apex.md))
>   hasta que un edge — tuyo o del motor — pase las 3 compuertas del harness
>   (bootstrap IC, permutación, walk-forward; neto de costos).
