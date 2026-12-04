"""Modelos de datos limpios que consume el resto de la aplicación.

Son independientes de la API de origen: si mañana cambiamos de fuente,
solo hay que adaptar el cliente y la limpieza, no los agentes ni la UI.
"""
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class TrainType(StrEnum):
    LONG_DISTANCE = "long_distance"
    COMMUTER = "commuter"


class Train(BaseModel):
    id: str
    train_code: str
    type: TrainType
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    delay_min: int
    product: str = "Desconocido"
    origin: str | None = None
    destination: str | None = None
    next_station: str | None = None
    corridor: str | None = None
    line: str | None = None
    speed_kmh: int | None = None
    observed_at: datetime


class AlertType(StrEnum):
    INCIDENCE = "INCIDENCE"
    INFO = "INFO"


class StationAlert(BaseModel):
    station_code: str
    text: str
    type: AlertType
    severity: str | None = None
    lines: list[str] = []
    applies_to_ld: bool = False
    applies_to_commuter: bool = False
    source: str | None = None


class ServiceAlert(BaseModel):
    """Aviso de servicio de Cercanías (Renfe Data, GTFS-RT)."""
    id: str
    text: str
    nucleo: str                 # p. ej. "Madrid"
    lines: list[str] = []       # p. ej. ["C4", "C5"]
    start: datetime | None = None
    end: datetime | None = None


class FleetSnapshot(BaseModel):
    trains: list[Train]
    updated_at: datetime
    discarded: int = 0  # registros descartados en la limpieza (métrica de calidad)
