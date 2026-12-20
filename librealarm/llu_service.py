from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

try:
    from pylibrelinkup import APIUrl, PyLibreLinkUp, RedirectError
except ImportError:  # Keep the interface available before dependencies are installed.
    APIUrl = None  # type: ignore[assignment,misc]
    PyLibreLinkUp = Any  # type: ignore[misc,assignment]
    RedirectError = Exception  # type: ignore[assignment,misc]

from .models import ConnectionState, DataSnapshot, PatientOption, Reading


class LibreLinkUpService:
    """Small adapter around the unofficial PyLibreLinkUp client."""

    def __init__(self) -> None:
        self._client: Any | None = None
        self._patients: dict[str, object] = {}
        self._selected_patient_id: str | None = None
        self._email = ""
        self._region = "EU2"

    @property
    def is_connected(self) -> bool:
        return self._client is not None

    @property
    def email(self) -> str:
        return self._email

    @property
    def region(self) -> str:
        return self._region

    def connect(
        self,
        email: str,
        password: str,
        region: str,
        patient_id: str = "",
    ) -> tuple[ConnectionState, DataSnapshot | None]:
        if APIUrl is None:
            raise RuntimeError(
                "Не установлен клиент LibreLinkUp. Выполните: pip install -r requirements.txt"
            )
        selected_region = APIUrl.from_string(region)
        client: Any | None = None
        for _attempt in range(3):
            client = PyLibreLinkUp(email=email, password=password, api_url=selected_region)
            try:
                client.authenticate()
                break
            except RedirectError as redirect:
                selected_region = redirect.region
        else:
            raise RuntimeError("LibreLinkUp несколько раз перенаправил запрос в другой регион.")

        patients = client.get_patients()
        if not patients:
            raise RuntimeError("К аккаунту не подключён ни один пациент в LibreLinkUp.")

        self._client = client
        self._email = email
        self._region = selected_region.name
        self._patients = {
            str(patient.patient_id): patient
            for patient in patients
        }

        patient_options = tuple(
            PatientOption(
                identifier=patient_id_value,
                label=" ".join(
                    part for part in (patient.first_name, patient.last_name) if part
                ) or patient_id_value,
            )
            for patient_id_value, patient in self._patients.items()
        )
        selected = patient_id if patient_id in self._patients else None
        if selected is None and len(patient_options) == 1:
            selected = patient_options[0].identifier
        self._selected_patient_id = selected

        state = ConnectionState(
            patients=patient_options,
            selected_patient_id=selected,
            patient_name=self._patient_name(selected) if selected else None,
            region=self._region,
        )
        snapshot = self.refresh() if selected else None
        return state, snapshot

    def select_patient(self, patient_id: str) -> DataSnapshot:
        if patient_id not in self._patients:
            raise ValueError("Выбранный пациент не найден в подключённом аккаунте.")
        self._selected_patient_id = patient_id
        return self.refresh()

    def refresh(self) -> DataSnapshot:
        if self._client is None:
            raise RuntimeError("Сначала подключите аккаунт LibreLinkUp в настройках.")
        if self._selected_patient_id is None:
            raise RuntimeError("Сначала выберите пациента на вкладке настроек.")

        patient = self._patients[self._selected_patient_id]
        latest = Reading.from_api(
            self._client.latest(patient_identifier=patient), include_trend=True
        )
        history = tuple(
            Reading.from_api(measurement)
            for measurement in self._client.graph(patient_identifier=patient)
        )
        return DataSnapshot(
            latest=latest,
            history=history,
            patient_name=self._patient_name(self._selected_patient_id),
            patient_id=self._selected_patient_id,
            fetched_at=datetime.now().astimezone(),
        )

    def _patient_name(self, patient_id: str | None) -> str:
        if patient_id is None:
            return ""
        patient = self._patients[patient_id]
        return " ".join(
            part for part in (patient.first_name, patient.last_name) if part
        ) or patient_id
