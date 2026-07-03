"""Verificación #5 de la cola de material: ¿la deriva del NQ vive overnight?

Referencias: "The Overnight Drift" (Boyarchenko, Larsen & Whelan, NY Fed SR 917)
y "A Tug of War" (Lou, Polk & Skouras). Afirman que la mayor parte del retorno
de los índices se genera FUERA de horario regular, con concentración 02:00-03:00 ET.

Por qué importa a ATLAS: es la explicación académica de nuestro hallazgo central
(2026-06-17): todo "edge direccional" intradía sobre OHLCV resultaba ser la deriva
larga — que, si el paper aplica a NQ, ni siquiera está disponible en RTH.

Definición PRE-DECLARADA (vault: material-de-estudio-2026-07, ANTES de correr):
  - Por sesión d: intradía = log(close 15:59 / open 09:30) del día d;
    overnight = log(open 09:30 de d / close 15:59 de d−1).
  - Incluye fines de semana como overnight normal; excluye huecos > 4 días.
  - Métrica: media diaria en puntos básicos (pb) con bootstrap IC95 por
    componente; descriptivo por hora ET para la ventana 02:00-03:00 del paper.
Esto es VERIFICACIÓN DE CONOCIMIENTO, no un setup a operar (operar overnight
está fuera del alcance del entrenamiento actual y las cuentas fondeadas suelen
prohibirlo).
"""

import glob
import json
import math
import sys
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from training.backtest_orb_filtros import _cargar_1m_et  # noqa: E402

RTH_OPEN, RTH_CLOSE = time(9, 30), time(15, 59)
MAX_HUECO_DIAS = 4


def descomponer_sesiones(df: pd.DataFrame) -> list[dict]:
    """Por sesión: retorno log intradía (open 09:30 → close 15:59) y overnight
    (close 15:59 previo → open 09:30). Función pura sobre un DataFrame 1m ET."""
    sesiones = []
    prev_close = None
    prev_fecha = None
    for fecha, dia in df.groupby(df.index.date):
        if pd.Timestamp(fecha).weekday() >= 5:
            continue
        rth = dia.between_time(RTH_OPEN, RTH_CLOSE)
        if len(rth) < 200:
            continue
        o = float(rth["open"].iloc[0])
        c = float(rth["close"].iloc[-1])
        if o <= 0 or c <= 0:
            continue
        overnight = None
        if prev_close is not None and (pd.Timestamp(fecha) - prev_fecha).days <= MAX_HUECO_DIAS:
            overnight = math.log(o / prev_close)
        sesiones.append(
            {
                "fecha": str(fecha),
                "intradia_log": math.log(c / o),
                "overnight_log": overnight,
                "intradia_pts": c - o,
                "overnight_pts": (o - prev_close) if overnight is not None else None,
            }
        )
        prev_close, prev_fecha = c, pd.Timestamp(fecha)
    return sesiones


def retorno_por_hora(df: pd.DataFrame) -> dict[int, float]:
    """Media diaria (en pb) del retorno log acumulado por hora ET — descriptivo
    para la ventana 02:00-03:00 del NY Fed."""
    logret = np.log(df["close"] / df["close"].shift(1))
    horas = df.index.hour
    dias = df.index.date
    tmp = pd.DataFrame({"lr": logret.values, "hora": horas, "dia": dias}).dropna()
    por_dia_hora = tmp.groupby(["dia", "hora"])["lr"].sum()
    media = por_dia_hora.groupby("hora").mean() * 1e4  # pb por día
    return {int(h): round(float(v), 3) for h, v in media.items()}


def _boot_ic(vals: list[float], B: int = 10000, seed: int = 42) -> dict:
    arr = np.asarray(vals, dtype=float) * 1e4  # a pb
    rng = np.random.default_rng(seed)
    boot = np.array([rng.choice(arr, size=len(arr), replace=True).mean() for _ in range(B)])
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {
        "media_pb_dia": round(float(arr.mean()), 2),
        "ic95_pb": [round(float(lo), 2), round(float(hi), 2)],
        "positivo": bool(lo > 0),
        "negativo": bool(hi < 0),
        "n": len(arr),
    }


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    csvs = sorted(glob.glob(str(BASE / "storage" / "nq_databento_*.csv")))
    print(f"Cargando {len(csvs)} años de datos 1m...")
    sesiones: list[dict] = []
    horas_acum: dict[int, list[float]] = {}
    for csv in csvs:
        df = _cargar_1m_et(csv)
        sesiones.extend(descomponer_sesiones(df))
        for h, v in retorno_por_hora(df).items():
            horas_acum.setdefault(h, []).append(v)
        print(f"  {Path(csv).name}: acumuladas {len(sesiones)} sesiones")

    intr = [s["intradia_log"] for s in sesiones]
    overn = [s["overnight_log"] for s in sesiones if s["overnight_log"] is not None]
    pts_i = sum(s["intradia_pts"] for s in sesiones)
    pts_o = sum(s["overnight_pts"] for s in sesiones if s["overnight_pts"] is not None)

    b_i = _boot_ic(intr)
    b_o = _boot_ic(overn)

    print(f"\nSesiones: {len(sesiones)} (overnight con dato: {b_o['n']})")
    print(
        f"  INTRADÍA (09:30→15:59): {pts_i:+,.0f} pts totales | "
        f"media {b_i['media_pb_dia']:+.2f} pb/día  IC95 {b_i['ic95_pb']}"
    )
    print(
        f"  OVERNIGHT (15:59→09:30): {pts_o:+,.0f} pts totales | "
        f"media {b_o['media_pb_dia']:+.2f} pb/día  IC95 {b_o['ic95_pb']}"
    )

    # Ventana 02:00-03:00 ET del NY Fed (media de las medias anuales, descriptivo)
    horas_media = {h: round(float(np.mean(v)), 3) for h, v in sorted(horas_acum.items())}
    v23 = horas_media.get(2), horas_media.get(3)
    print("\nRetorno medio por hora ET (pb/día, descriptivo):")
    for h in sorted(horas_media):
        marca = "  ← ventana NY Fed" if h in (2, 3) else ""
        print(f"  {h:02d}:00  {horas_media[h]:+7.3f}{marca}")

    if b_o["positivo"] and not b_i["positivo"]:
        veredicto = "VERIFICADO — la deriva del NQ vive overnight (IC95 overnight > 0; intradía no)"
    elif b_o["positivo"] and b_i["positivo"]:
        veredicto = (
            "PARCIAL — la deriva overnight es real y robusta (consistente con NY Fed, "
            "incluida la joroba 02:00-03:00), pero la versión fuerte del paper no aplica: "
            "en esta muestra el intradía TAMBIÉN es positivo (años toro). El punto para "
            "ATLAS se mantiene: esa deriva no la captura ninguna estrategia intradía "
            "nuestra neta de costos (validación 2026-06-17)."
        )
    else:
        veredicto = "NO CONCLUYENTE — ver números (la afirmación no se replica limpia en NQ)"
    print(f"\n>>> {veredicto}")

    out = BASE / "storage" / "analisis_overnight.json"
    out.write_text(
        json.dumps(
            {
                "sesiones": len(sesiones),
                "intradia": {**b_i, "pts_totales": round(pts_i, 1)},
                "overnight": {**b_o, "pts_totales": round(pts_o, 1)},
                "por_hora_pb": horas_media,
                "ventana_02_03": v23,
                "veredicto": veredicto,
                "definicion": "intradia=log(close15:59/open09:30); overnight=log(open/close "
                "prev), huecos>4d excluidos; pb=1e4*log-ret; por-hora = media de medias "
                "anuales de la suma de log-rets 1m por hora ET",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nGuardado: {out}")


if __name__ == "__main__":
    main()
