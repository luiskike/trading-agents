"""Estudio de comportamiento del mercado — conocimiento explícito desde datos.

Sintetiza lo acumulado en la DB (velas 1m/1h, outputs del RegimeAgent) en
conocimiento documentado del NQ, actualizado a diario:

  1. Perfil por hora (ET): volatilidad, ruido/whipsaw y persistencia de
     tendencia — qué horas se mueven limpio y cuáles son puro ruido.
  2. Regímenes: distribución, duración típica y transiciones más comunes.
  3. Comportamiento por día de la semana.

Salidas:
  - Vault Obsidian: Wiki/comportamiento-mercado.md (legible, con conclusiones)
  - storage/comportamiento_mercado.json (consumible por agentes en el futuro,
    ej. F5 de sesión con valores medidos en vez de fijos)

Solo lectura de la DB; corre fuera de horario (09:05 UTC). Sin dependencias
nuevas: pandas/numpy ya presentes.
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

logger = logging.getLogger("ATLAS")

_CFG_PATH = Path(__file__).parent.parent / "config.yaml"
_JSON_OUT = Path(__file__).parent.parent / "storage" / "comportamiento_mercado.json"
MIN_VELAS_1M = 2000  # mínimo para que el perfil horario tenga sentido


def _vault_path() -> Path | None:
    try:
        cfg = yaml.safe_load(_CFG_PATH.read_text(encoding="utf-8"))
        if cfg.get("obsidian", {}).get("activo", False):
            return Path(cfg["obsidian"]["vault_path"])
    except Exception:
        pass
    return None


def _df_1m():
    import pandas as pd

    from data.db import connect

    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, open, high, low, close FROM market_data "
            "WHERE interval='1m' ORDER BY timestamp"
        ).fetchall()
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])
    idx = pd.DatetimeIndex(pd.to_datetime(df.pop("ts"), utc=True))
    df.index = idx.tz_convert("America/New_York")
    return df.astype(float)


def _perfil_horario(df):
    """Por hora ET: volatilidad media (rango 1m), índice de whipsaw (cambios
    de signo del retorno 1m) y persistencia de tendencia 15m."""
    import numpy as np

    df = df.copy()
    df["rango"] = df["high"] - df["low"]
    df["ret"] = df["close"].diff()
    df["flip"] = (np.sign(df["ret"]) != np.sign(df["ret"].shift(1))) & (df["ret"] != 0)
    por_hora = df.groupby(df.index.hour).agg(
        rango_medio=("rango", "mean"),
        whipsaw=("flip", "mean"),
        velas=("rango", "size"),
    )

    # Persistencia 15m: P(el retorno de la próxima vela 15m tiene el mismo
    # signo que la actual), por hora
    c15 = df["close"].resample("15min").last().dropna()
    r15 = c15.diff().dropna()
    mismo = (np.sign(r15) == np.sign(r15.shift(1))) & (r15 != 0)
    persist = mismo.groupby(mismo.index.hour).mean()

    out = {}
    for hora, fila in por_hora.iterrows():
        if fila["velas"] < 30:
            continue
        out[int(hora)] = {
            "rango_medio_pts": round(float(fila["rango_medio"]), 2),
            "whipsaw": round(float(fila["whipsaw"]), 3),
            "persistencia_15m": (
                round(float(persist.get(hora)), 3) if hora in persist.index else None
            ),
            "velas": int(fila["velas"]),
        }
    return out


def _estadisticas_regimen():
    """Distribución, duración media (en ciclos ~1min) y transiciones de los
    regímenes del RegimeAgent."""
    from data.db import connect

    with connect() as conn:
        rows = conn.execute(
            "SELECT timestamp, output_json FROM agent_outputs "
            "WHERE agent_name='RegimeAgent' ORDER BY timestamp"
        ).fetchall()
    if len(rows) < 100:
        return {}
    secuencia = []
    for _, oj in rows:
        try:
            r = json.loads(oj).get("regimen")
            if r:
                secuencia.append(r)
        except Exception:
            continue
    if not secuencia:
        return {}

    # Rachas (duración) y transiciones
    rachas, transiciones = [], {}
    actual, n = secuencia[0], 1
    for r in secuencia[1:]:
        if r == actual:
            n += 1
        else:
            rachas.append((actual, n))
            transiciones[(actual, r)] = transiciones.get((actual, r), 0) + 1
            actual, n = r, 1
    rachas.append((actual, n))

    total = len(secuencia)
    regimenes = {}
    for nombre in set(s for s, _ in rachas):
        duraciones = [d for s, d in rachas if s == nombre]
        regimenes[nombre] = {
            "porcentaje_tiempo": round(sum(1 for s in secuencia if s == nombre) / total, 3),
            "duracion_media_ciclos": round(sum(duraciones) / len(duraciones), 1),
            "episodios": len(duraciones),
        }
    trans_top = sorted(transiciones.items(), key=lambda kv: -kv[1])[:8]
    return {
        "regimenes": regimenes,
        "transiciones_top": [{"de": a, "a": b, "veces": v} for (a, b), v in trans_top],
        "muestras": total,
    }


def _por_dia_semana(df):
    """Rango y dirección neta del día por día de la semana (datos 1m)."""
    diario = df["close"].resample("1D").agg(["first", "last"]).dropna()
    rango_d = (df["high"].resample("1D").max() - df["low"].resample("1D").min()).dropna()
    out = {}
    nombres = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
    for dow in range(5):
        mask = diario.index.dayofweek == dow
        if mask.sum() == 0:
            continue
        neto = (diario["last"] - diario["first"])[mask]
        out[nombres[dow]] = {
            "dias": int(mask.sum()),
            "rango_medio_pts": round(float(rango_d[rango_d.index.dayofweek == dow].mean()), 1),
            "cambio_neto_medio_pts": round(float(neto.mean()), 1),
            "dias_alcistas": int((neto > 0).sum()),
        }
    return out


def estudiar() -> dict:
    df = _df_1m()
    if df is None or len(df) < MIN_VELAS_1M:
        n = 0 if df is None else len(df)
        logger.info("EstudioMercado: velas 1m insuficientes (%d/%d)", n, MIN_VELAS_1M)
        return {"estado": "insuficiente", "velas": n}

    resultado = {
        "estado": "ok",
        "generado": datetime.utcnow().isoformat(),
        "ventana": {
            "desde": str(df.index[0]),
            "hasta": str(df.index[-1]),
            "velas_1m": len(df),
        },
        "perfil_horario_et": _perfil_horario(df),
        "regimenes": _estadisticas_regimen(),
        "dia_semana": _por_dia_semana(df),
    }

    _JSON_OUT.write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    _escribir_vault(resultado)
    logger.info("EstudioMercado: estudio actualizado (%d velas 1m)", len(df))
    return resultado


def _conclusiones(r: dict) -> list[str]:
    """Conclusiones automáticas legibles a partir de las métricas."""
    concl = []
    perfil = r.get("perfil_horario_et", {})
    if perfil:
        items = [(h, v) for h, v in perfil.items() if v.get("persistencia_15m") is not None]
        if items:
            mejor = max(items, key=lambda kv: kv[1]["persistencia_15m"])
            peor = max(items, key=lambda kv: kv[1]["whipsaw"])
            concl.append(
                f"La hora con tendencia más limpia es {mejor[0]:02d}:00 ET "
                f"(persistencia 15m {mejor[1]['persistencia_15m']:.0%}); la de "
                f"más ruido/whipsaw es {peor[0]:02d}:00 ET "
                f"(whipsaw {peor[1]['whipsaw']:.0%})."
            )
    reg = r.get("regimenes", {}).get("regimenes", {})
    if reg:
        dominante = max(reg.items(), key=lambda kv: kv[1]["porcentaje_tiempo"])
        concl.append(
            f"Régimen dominante: {dominante[0]} "
            f"({dominante[1]['porcentaje_tiempo']:.0%} del tiempo, duración "
            f"media {dominante[1]['duracion_media_ciclos']:.0f} ciclos)."
        )
    dias = r.get("dia_semana", {})
    if dias:
        movido = max(dias.items(), key=lambda kv: kv[1]["rango_medio_pts"])
        concl.append(
            f"El día con más rango medio es {movido[0]} ({movido[1]['rango_medio_pts']:.0f} pts)."
        )
    return concl


def _escribir_vault(r: dict):
    vault = _vault_path()
    if vault is None:
        return
    destino = vault / "Wiki" / "comportamiento-mercado.md"
    destino.parent.mkdir(parents=True, exist_ok=True)

    v = r["ventana"]
    lineas = [
        "# Comportamiento del mercado NQ (estudio automático)",
        "",
        f"Actualizado: {r['generado'][:10]} | Ventana: {v['desde'][:10]} → "
        f"{v['hasta'][:10]} ({v['velas_1m']} velas 1m)",
        "",
        "> Generado a diario por tools/estudio_mercado.py desde los datos",
        "> acumulados. Conocimiento del instrumento, independiente de si se",
        "> operó o no.",
        "",
        "## Conclusiones",
        "",
    ]
    lineas += [f"- {c}" for c in _conclusiones(r)] or ["- (sin datos suficientes)"]

    lineas += [
        "",
        "## Perfil por hora (ET)",
        "",
        "| Hora | Rango medio 1m | Whipsaw | Persistencia 15m | Velas |",
        "|-----:|---------------:|--------:|-----------------:|------:|",
    ]
    for h in sorted(r.get("perfil_horario_et", {})):
        d = r["perfil_horario_et"][h]
        pers = f"{d['persistencia_15m']:.0%}" if d.get("persistencia_15m") is not None else "—"
        lineas.append(
            f"| {h:02d}:00 | {d['rango_medio_pts']:.1f} pts | "
            f"{d['whipsaw']:.0%} | {pers} | {d['velas']} |"
        )

    reg = r.get("regimenes", {})
    if reg.get("regimenes"):
        lineas += [
            "",
            "## Regímenes de mercado",
            "",
            "| Régimen | % del tiempo | Duración media | Episodios |",
            "|---------|-------------:|---------------:|----------:|",
        ]
        for nombre, d in sorted(
            reg["regimenes"].items(), key=lambda kv: -kv[1]["porcentaje_tiempo"]
        ):
            lineas.append(
                f"| {nombre} | {d['porcentaje_tiempo']:.0%} | "
                f"{d['duracion_media_ciclos']:.0f} ciclos | {d['episodios']} |"
            )
        lineas += [
            "",
            "Transiciones más comunes: "
            + ", ".join(
                f"{t['de']}→{t['a']} ({t['veces']})" for t in reg.get("transiciones_top", [])[:5]
            ),
        ]

    dias = r.get("dia_semana", {})
    if dias:
        lineas += [
            "",
            "## Por día de la semana",
            "",
            "| Día | Rango medio | Cambio neto medio | Días alcistas |",
            "|-----|------------:|------------------:|--------------:|",
        ]
        for nombre, d in dias.items():
            lineas.append(
                f"| {nombre} | {d['rango_medio_pts']:.0f} pts | "
                f"{d['cambio_neto_medio_pts']:+.0f} pts | "
                f"{d['dias_alcistas']}/{d['dias']} |"
            )

    destino.write_text("\n".join(lineas), encoding="utf-8")
    logger.info("EstudioMercado: escrito en Wiki/comportamiento-mercado.md")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    r = estudiar()
    print(
        json.dumps(
            {
                "estado": r["estado"],
                "conclusiones": _conclusiones(r) if r["estado"] == "ok" else [],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
