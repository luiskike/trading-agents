"""
Recolector de sentiment de mercado gratuito (solo recopilación de datos).

Usa titulares de noticias de yfinance (^IXIC, QQQ) + un lexicon simple de
palabras positivas/negativas para estimar un score de sentiment [-1, 1].
Se guarda en SQLite (market_sentiment) para análisis futuro -- TODAVÍA no
influye en las decisiones de SignalAgent (fase de recopilación de datos,
ver memoria del proyecto).

Uso:
    python tools/sentiment_collector.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yfinance as yf

from data.db import crear_tablas, guardar_sentiment

TICKERS = ["^IXIC", "QQQ"]

POSITIVAS = [
    "rally",
    "rallies",
    "surge",
    "soar",
    "jump",
    "jumps",
    "gain",
    "gains",
    "rebound",
    "climb",
    "climbs",
    "record high",
    "bullish",
    "optimis",
    "beat",
    "beats",
    "recovery",
    "rises",
    "rose",
    "upbeat",
    "strong",
    "boost",
    "advances",
]
NEGATIVAS = [
    "drop",
    "drops",
    "fall",
    "falls",
    "plunge",
    "slump",
    "sell-off",
    "selloff",
    "tumble",
    "decline",
    "crash",
    "recession",
    "bearish",
    "fear",
    "fears",
    "losses",
    "lower",
    "downgrade",
    "weak",
    "warns",
    "warn",
    "risk",
    "concern",
    "concerns",
    "slide",
    "slides",
]


def _score_titular(texto: str) -> int:
    t = texto.lower()
    pos = sum(1 for p in POSITIVAS if p in t)
    neg = sum(1 for n in NEGATIVAS if n in t)
    return pos - neg


def recolectar() -> dict:
    crear_tablas()
    detalle = []
    for ticker in TICKERS:
        try:
            news = yf.Ticker(ticker).news or []
        except Exception as exc:
            print(f"[SentimentCollector] {ticker}: error obteniendo noticias: {exc}")
            continue
        for item in news[:10]:
            c = item.get("content", {})
            titulo = c.get("title", "")
            resumen = c.get("summary", "")
            if not titulo:
                continue
            s = _score_titular(f"{titulo} {resumen}")
            detalle.append(
                {
                    "ticker": ticker,
                    "titulo": titulo,
                    "fecha": c.get("pubDate", ""),
                    "score": s,
                }
            )

    if not detalle:
        print("[SentimentCollector] Sin titulares disponibles.")
        return {"score": 0.0, "n_titulares": 0}

    total = sum(d["score"] for d in detalle)
    n = len(detalle)
    score_norm = max(-1.0, min(1.0, total / n))

    guardar_sentiment(fuente="yfinance_news", score=score_norm, n_titulares=n, detalle=detalle)

    print(f"[SentimentCollector] {n} titulares | score promedio: {score_norm:+.2f}")
    for d in detalle:
        signo = "+" if d["score"] > 0 else ("-" if d["score"] < 0 else "·")
        print(f"  [{signo}] ({d['ticker']}) {d['titulo'][:80]}")

    return {"score": score_norm, "n_titulares": n}


if __name__ == "__main__":
    recolectar()
