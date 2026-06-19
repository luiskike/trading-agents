import json
import sys
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from data.db import connect, insertar_output_agente


class AgentBase(ABC):
    def __init__(self, name: str):
        self.name = name
        self.last_output = None
        self.last_confidence = None
        self.last_timestamp = None

    @abstractmethod
    def analizar(self, df):
        pass

    def guardar_output(self, output_json: dict, confidence: float):
        insertar_output_agente(self.name, output_json, confidence)
        self.last_output = output_json
        self.last_confidence = confidence
        self.last_timestamp = datetime.utcnow().isoformat()

    def obtener_ultimo_output(self):
        with connect() as conn:
            row = conn.execute(
                "SELECT timestamp, output_json, confidence "
                "FROM agent_outputs WHERE agent_name=? ORDER BY timestamp DESC LIMIT 1",
                (self.name,),
            ).fetchone()
        if row:
            return {
                "timestamp": row[0],
                "output": json.loads(row[1]),
                "confidence": row[2],
            }
        return None
