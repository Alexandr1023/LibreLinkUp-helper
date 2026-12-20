from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

MMOL_PER_MGDL = 1 / 18.0182


@dataclass(frozen=True, slots=True)
class Reading:
    timestamp: datetime
    value_mg_dl: float
    trend: int = 0

    @classmethod
    def from_api(cls, measurement: object, *, include_trend: bool = False) -> "Reading":
        timestamp = getattr(measurement, "timestamp")
        value_mg_dl = float(getattr(measurement, "value_in_mg_per_dl", 0) or 0)
        if value_mg_dl <= 0:
            raw_value = float(getattr(measurement, "value", 0) or 0)
            units = int(getattr(measurement, "glucose_units", 0) or 0)
            # The API's ValueInMgPerDl is normally present. This fallback keeps
            # older payloads usable when only the displayed value is returned.
            value_mg_dl = raw_value * 18.0182 if units == 1 else raw_value

        trend_value = getattr(measurement, "trend", 0) if include_trend else 0
        try:
            trend = int(trend_value)
        except (TypeError, ValueError):
            trend = 0
        return cls(timestamp=timestamp, value_mg_dl=value_mg_dl, trend=trend)

    def in_unit(self, unit: str) -> float:
        if unit == "mmol/L":
            return self.value_mg_dl * MMOL_PER_MGDL
        return self.value_mg_dl


@dataclass(frozen=True, slots=True)
class PatientOption:
    identifier: str
    label: str


@dataclass(frozen=True, slots=True)
class DataSnapshot:
    latest: Reading
    history: tuple[Reading, ...]
    patient_name: str
    patient_id: str
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class ConnectionState:
    patients: tuple[PatientOption, ...]
    selected_patient_id: str | None
    patient_name: str | None
    region: str


@dataclass(frozen=True, slots=True)
class DataEvent:
    occurred_at: datetime
    category: str
    details: str
    carbohydrates_g: float | None = None
    bread_units: float | None = None
    insulin_units: float | None = None
    insulin_name: str = ""
