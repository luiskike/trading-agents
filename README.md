# Trading Agents — Multi-Agent Research System for Index Futures

[![CI](https://github.com/luiskike/trading-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/luiskike/trading-agents/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

A multi-agent system that analyzes Nasdaq-100 futures (NQ/MNQ), trades them autonomously
on a paper account, and — critically — **puts every strategy it discovers through a
statistical validation harness before any real money is allowed near it.**

So far, that harness has rejected every directional edge the system found. No real capital
has been deployed. That result is the point of this repository: the interesting engineering
here is the machinery that tells you when you *don't* have an edge.

```
Market data → 11 analysis agents → strategy signals → validation harness → [GATE] → execution
                                                             ↓
                                                    rejected (PF ≈ 1.0)
```

<p align="center">
  <img src="docs/img/profesor_app.png" width="460"
       alt="Profesor ATLAS desktop app: live NQ candlestick chart with regime context and real-time coaching">
  <br>
  <em>The Profesor desktop app — live NQ context, regime detection and real-time coaching,
  built on top of the same engine (UI in Spanish).</em>
</p>

---

## Why this project exists

Most retail trading repositories show a backtest with a rising equity curve and stop there.
Backtests are easy to fool: survivorship, look-ahead bias, multiple-testing, and ignored
transaction costs will all manufacture a profitable-looking curve out of noise.

This system was built the other way around. The execution engine came first, but the
component it is gated behind is a **validation harness** that a strategy must survive
before it can be promoted:

| Gate | What it tests | Rejects |
|------|---------------|---------|
| **Bootstrap confidence interval** | Is the profit factor distinguishable from 1.0? | Results driven by a handful of lucky trades |
| **Permutation test** | Does the signal beat randomly shuffled labels? | Patterns that are artifacts of the sample |
| **Walk-forward** | Does it hold out-of-sample, period after period? | Overfit parameter sets |
| **Net of costs** | Does it survive commissions and slippage? | Edges smaller than the spread |

A strategy that fails any gate does not get deployed, regardless of how good its backtest
looked. Selection protocols are **pre-declared in code before the test is run**, so the
outcome cannot be rationalized after the fact.

## Findings

Honest negative results, which are the actual output of the research so far:

- **Directional OHLCV signals on NQ have no tradeable edge.** Profit factor ≈ 1.0 across
  8 years of tick-derived data. Re-tested on BTC and ETH: what looks like signal is
  long-side drift. Real-money deployment remains gated.
- **A meta-labeling layer over the primary signal scored AUC ≈ 0.5** — no better than
  chance on the available sample.
- **Trailing-stop level barely matters.** A 26,000-trade backtest sweep across levels moved
  expectancy by ~$0.45/trade — inside the noise. An expensive live experiment was cancelled
  on this evidence.
- **Market-neutral ETF pairs: not confirmed.** The pre-declared selection protocol worked
  (it picked EWA–EWC and KO–PEP, and correctly rejected the QQQ–SPY control), but the
  candidates broke down in the test window. Universe and rules are frozen for a
  pre-registered re-examination.

## Architecture

**Analysis layer** — 11 independent agents, each owning one question about market state:
technical structure, regime (HMM-based), volatility, volume, session, day type,
cross-asset correlation, macro context, and risk sizing. Agents implement a common base
interface and are composable.

**Strategy layer** — 5 pluggable strategies behind one interface: opening-range breakout,
VWAP pullback, EMA trend, first pullback, supply/demand zones.

**Prediction layer** — LSTM (TensorFlow/Keras) trained on 8 years of Databento NQ data,
plus an XGBoost meta-labeling prototype and an HMM regime classifier built to be causal
(no look-ahead in state assignment).

**Execution layer** — broker-agnostic by design: a `BrokerConnector` protocol with a
dispatching factory, so adding a venue means implementing the protocol, not editing the
engine. Currently implements Interactive Brokers (paper) and a simulated broker.

**Reliability layer** — the engine runs unattended for weeks, so it carries a watchdog
process, single-instance guards, staleness detection on the price feed, automatic
reconnection with client-ID rotation, crash recovery that rebuilds state from the database,
and Telegram alerting.

**Interfaces** — a desktop coaching app (CustomTkinter, packaged to `.exe` with PyInstaller),
a multi-user web app (Starlette/Uvicorn), and a Streamlit dashboard.

## Tech stack

`Python 3.12` · `TensorFlow/Keras` · `scikit-learn` · `XGBoost` · `pandas` · `NumPy` · `SciPy`
· `SQLite` · `Starlette/Uvicorn` · `Streamlit` · `CustomTkinter` · `APScheduler` ·
`Interactive Brokers API` · `Databento` · `pytest` · `ruff` · `pre-commit` · `GitHub Actions`

## Repository layout

```
agents/      11 analysis agents + 5 pluggable strategies
core/        engine, broker abstraction, scheduler, watchdog, notifications
training/    backtesting, validation harness, model training, research experiments
tools/       data ingestion, diagnostics, pattern discovery, MCP server
ui/ web/     desktop app, web app, dashboard
tests/       26 test modules
docs/        architecture, roadmap, operating guides
```

## Running it

```bash
git clone https://github.com/luiskike/trading-agents.git
cd trading-agents
python -m venv venv && venv\Scripts\activate     # Windows
pip install -r requirements.txt

cp config.example.yaml config.yaml               # then edit for your setup
```

`config.example.yaml` ships with `broker.tipo: ib_paper`. Set it to `simulado` to run with
no broker at all (prices from yfinance, simulated fills) — that is the fastest way to see
the system work end to end.

Run the validation harness against a strategy idea:

```bash
python training/validar_idea.py
```

Run the test suite:

```bash
pytest -q tests/
```

## Notes

This is a personal research project, not investment advice and not a product. It trades a
paper account. The documentation in `docs/` is written in Spanish; the code is a mix of
Spanish domain naming and English technical terms.

## License

MIT — see [LICENSE](LICENSE).
