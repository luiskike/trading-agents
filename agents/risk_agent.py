import sys
import yaml
import logging
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytz
import pandas_ta as ta
from agents.base import AgentBase
from data.db import connect
from data.yfinance_loader import cargar_dataframe

logger = logging.getLogger("ATLAS")

TICK_SIZE = 0.25
EASTERN   = pytz.timezone("America/New_York")
_CFG_PATH = Path(__file__).parent.parent / "config.yaml"


class RiskAgent(AgentBase):
    def __init__(self):
        super().__init__("RiskAgent")
        cfg = yaml.safe_load(_CFG_PATH.read_text())
        self.capital        = float(cfg["trading"]["capital_inicial"])
        self.valor_por_tick = float(cfg["trading"]["valor_tick_mnq"])

    # ── Helpers de config ─────────────────────────────────────────────────────

    def _cfg(self) -> dict:
        return yaml.safe_load(_CFG_PATH.read_text())

    def _modo_actual(self) -> str:
        return self._cfg().get("sistema", {}).get("modo_actual", "aprendizaje")

    def _modo_cfg(self, modo: str) -> dict:
        """Parámetros del modo desde config.yaml → modos.{modo}."""
        return self._cfg().get("modos", {}).get(modo, {})

    def _apex_cfg(self) -> dict:
        return self._cfg().get("apex_reglas", {})

    # ── P&L ──────────────────────────────────────────────────────────────────

    def _drawdown_hoy(self, precio_actual: float | None = None) -> float:
        """PnL realizado del día + PnL flotante de ops abiertas."""
        today = datetime.utcnow().strftime("%Y-%m-%d")
        with connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(pnl), 0.0) FROM trades "
                "WHERE fecha_cierre >= ? AND pnl IS NOT NULL",
                (today,)
            ).fetchone()
            pnl_cerrado = float(row[0])

            pnl_flotante = 0.0
            if precio_actual is not None:
                ops = conn.execute(
                    "SELECT precio_entrada, direccion FROM trades "
                    "WHERE fecha_cierre IS NULL AND autonoma=1"
                ).fetchall()
                for entrada, direccion in ops:
                    e = float(entrada or 0)
                    pnl_flotante += (precio_actual - e) * 2.0 if direccion == "BUY" \
                                    else (e - precio_actual) * 2.0

        return pnl_cerrado + pnl_flotante

    def _drawdown_total(self) -> float:
        """PnL acumulado de TODAS las operaciones cerradas (límite Apex total)."""
        with connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(pnl), 0.0) FROM trades WHERE pnl IS NOT NULL"
            ).fetchone()
        return float(row[0])

    # ── Horario ───────────────────────────────────────────────────────────────

    def _fuera_de_horario(self, modo_cfg: dict) -> tuple[bool, str]:
        """(fuera_de_horario, razon). Solo relevante si modo_cfg.horario_activo=True."""
        if not modo_cfg.get("horario_activo", False):
            return False, ""

        inicio_str = modo_cfg.get("horario_inicio", "09:30")
        fin_str    = modo_cfg.get("horario_fin",    "14:45")
        now_et     = datetime.now(EASTERN)
        now_min    = now_et.hour * 60 + now_et.minute

        ini_h, ini_m = map(int, inicio_str.split(":"))
        fin_h, fin_m = map(int, fin_str.split(":"))
        ini_min  = ini_h * 60 + ini_m
        fin_min  = fin_h * 60 + fin_m

        if now_min < ini_min:
            return True, f"Antes de {inicio_str} ET — sin nuevas entradas."
        if now_min >= fin_min:
            return True, f"Pasadas las {fin_str} ET — sin nuevas entradas."
        return False, ""

    # ── analizar ─────────────────────────────────────────────────────────────

    def analizar(self, df):
        if len(df) < 20:
            raise ValueError("Se necesitan al menos 20 velas para calcular ATR.")

        precio_actual = float(df["close"].iloc[-1])

        df_1h = cargar_dataframe(50, interval="1h")
        atr_df = df_1h if len(df_1h) >= 20 else df.copy()

        atr_series = ta.atr(atr_df["high"], atr_df["low"], atr_df["close"], length=14)
        atr = float(atr_series.iloc[-1])

        riesgo_max  = self.capital * 0.01
        stop_puntos = 2 * atr
        take_puntos = 3 * atr

        stop_ticks = stop_puntos / TICK_SIZE
        tamano = riesgo_max / (stop_ticks * self.valor_por_tick)
        tamano = max(1, round(tamano))

        stop_loss_buy    = round(precio_actual - stop_puntos, 2)
        take_profit_buy  = round(precio_actual + take_puntos, 2)
        stop_loss_sell   = round(precio_actual + stop_puntos, 2)
        take_profit_sell = round(precio_actual - take_puntos, 2)

        drawdown  = self._drawdown_hoy(precio_actual)
        modo      = self._modo_actual()
        modo_cfg  = self._modo_cfg(modo)

        fuera_horario, razon_horario = self._fuera_de_horario(modo_cfg)

        # ── Lógica por modo ───────────────────────────────────────────────────

        if modo == "aprendizaje":
            dd_pct = float(modo_cfg.get("drawdown_max", 0.10))
            limite = self.capital * dd_pct
            if drawdown <= -limite:
                operar = False
                explicacion = (
                    f"[Aprendizaje] BLOQUEADO. Drawdown ${drawdown:.2f} "
                    f"supera límite ${-limite:.0f} ({dd_pct:.0%})."
                )
            else:
                operar = True
                explicacion = (
                    f"[Aprendizaje] Riesgo OK. Tamaño: {tamano} contrato(s). "
                    f"Stop: {stop_puntos:.1f} pts | Target: {take_puntos:.1f} pts | "
                    f"ATR: {atr:.1f}."
                )

        elif modo == "transicion":
            dd_pct = float(modo_cfg.get("drawdown_max", 0.05))
            limite = self.capital * dd_pct
            if drawdown <= -limite:
                operar = False
                explicacion = (
                    f"[Transicion] BLOQUEADO. Drawdown ${drawdown:.2f} "
                    f"supera límite ${-limite:.0f} ({dd_pct:.0%})."
                )
            elif fuera_horario:
                operar = False
                explicacion = f"[Transicion] BLOQUEADO. {razon_horario}"
            else:
                operar = True
                explicacion = (
                    f"[Transicion] Riesgo OK. Tamaño: {tamano} contrato(s). "
                    f"Stop: {stop_puntos:.1f} pts | Target: {take_puntos:.1f} pts | "
                    f"ATR: {atr:.1f}."
                )

        else:  # modo == "real" — reglas Apex completas
            apex          = self._apex_cfg()
            max_dd_dia    = float(modo_cfg.get("max_perdida_diaria")
                                  or apex.get("max_perdida_diaria", 1500))
            max_dd_total  = float(modo_cfg.get("max_perdida_total")
                                  or apex.get("max_perdida_total",  2500))
            max_contratos = int(apex.get("max_contratos", 1))
            dd_total      = self._drawdown_total()
            tamano        = min(tamano, max_contratos)

            if drawdown <= -max_dd_dia:
                operar = False
                explicacion = (
                    f"[Real/Apex] BLOQUEADO. Pérdida diaria ${drawdown:.2f} "
                    f"supera límite ${-max_dd_dia:.0f}."
                )
            elif dd_total <= -max_dd_total:
                operar = False
                explicacion = (
                    f"[Real/Apex] BLOQUEADO. Pérdida total ${dd_total:.2f} "
                    f"supera límite ${-max_dd_total:.0f}."
                )
            elif fuera_horario:
                operar = False
                explicacion = f"[Real/Apex] BLOQUEADO. {razon_horario}"
            else:
                operar = True
                explicacion = (
                    f"[Real/Apex] Riesgo OK. Tamaño: {tamano} contrato(s) "
                    f"(máx Apex: {max_contratos}). "
                    f"Stop: {stop_puntos:.1f} pts | Target: {take_puntos:.1f} pts | "
                    f"ATR: {atr:.1f}."
                )

        output = {
            "tamano_posicion":  tamano,
            "stop_loss":        stop_loss_buy,
            "take_profit":      take_profit_buy,
            "stop_loss_sell":   stop_loss_sell,
            "take_profit_sell": take_profit_sell,
            "atr":              round(atr, 2),
            "stop_puntos":      round(stop_puntos, 2),
            "take_puntos":      round(take_puntos, 2),
            "drawdown_hoy":     round(drawdown, 2),
            "operar":           operar,
            "modo":             modo,
            "explicacion":      explicacion,
        }

        self.guardar_output(output, 1.0)
        return output
