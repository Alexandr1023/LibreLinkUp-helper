from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .paths import SETTINGS_PATH


@dataclass(slots=True)
class AppSettings:
    email: str = ""
    region: str = "EU2"
    patient_id: str = ""
    unit: str = "mmol/L"
    poll_interval_minutes: int = 5
    low_threshold_mg_dl: float | None = None
    high_threshold_mg_dl: float | None = None


class SettingsStore:
    def __init__(self, path: Path = SETTINGS_PATH) -> None:
        self.path = path

    def load(self) -> AppSettings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return AppSettings(
                email=str(raw.get("email", "")),
                region=str(raw.get("region", "EU2")),
                patient_id=str(raw.get("patient_id", "")),
                unit=raw.get("unit", "mmol/L") if raw.get("unit") in {"mmol/L", "mg/dL"} else "mmol/L",
                poll_interval_minutes=int(raw.get("poll_interval_minutes", 5)),
                low_threshold_mg_dl=self._optional_number(raw.get("low_threshold_mg_dl")),
                high_threshold_mg_dl=self._optional_number(raw.get("high_threshold_mg_dl")),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return AppSettings()

    def save(self, settings: AppSettings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(asdict(settings), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    @staticmethod
    def _optional_number(value: object) -> float | None:
        if value is None or value == "":
            return None
        return float(value)
