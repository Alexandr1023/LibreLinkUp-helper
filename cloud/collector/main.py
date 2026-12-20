from __future__ import annotations

import logging
import math
import os
import time
import warnings
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

import requests
from pydantic import ValidationError
from pylibrelinkup import (
    APIUrl,
    AuthenticationError,
    EmailVerificationError,
    LLUAPIRateLimitError,
    PrivacyPolicyError,
    PyLibreLinkUp,
    RedirectError,
    TermsOfUseError,
)
from pylibrelinkup.models.login import LoginResponse


LOGGER = logging.getLogger(__name__)
TABLE_NAME = "readings"
OVERLAP = timedelta(minutes=5)
HTTP_TIMEOUT = (3.05, 10.0)

_llu_client: "TimedLibreLinkUp | None" = None
_patient_id: str | None = None
_driver: Any | None = None
_query_pool: Any | None = None


@dataclass(frozen=True, slots=True)
class GlucoseRecord:
    timestamp_utc: str
    value_mg_dl: float
    trend: int = 0


class LoginResponseShapeError(AuthenticationError):
    """Authentication response did not match the client schema; diagnostic is value-free."""

    def __init__(self, diagnostic: str) -> None:
        super().__init__("LibreLinkUp login response did not match the expected schema.")
        self.safe_diagnostic = diagnostic


def _safe_validation_summary(error: ValidationError) -> str:
    issues = error.errors(include_input=False)
    paths = sorted(
        {
            ".".join(
                "".join(char for char in str(part) if char.isalnum() or char in "._-")[:48]
                for part in issue.get("loc", ())
            )
            for issue in issues
            if issue.get("loc")
        }
    )
    error_types = sorted(
        {str(issue.get("type", "validation_error")) for issue in issues}
    )
    return (
        f"response_fields={','.join(paths[:8]) or 'unknown'}; "
        f"validation_types={','.join(error_types[:8]) or 'unknown'}"
    )


def _safe_mapping_keys(value: object) -> str:
    if not isinstance(value, dict):
        return "not_object"
    keys = sorted(
        "".join(char for char in str(key) if char.isalnum() or char in "._-")[:48]
        for key in value
    )
    return ",".join(keys[:12]) or "none"


def _classify_error_text(text: str) -> str | None:
    text = text.casefold()
    if any(term in text for term in ("invalid credential", "invalid password", "unauthorized", "authentication failed", "неверн", "неправильн")):
        return "credential_rejection"
    if any(term in text for term in ("verify", "verification", "подтвержд")):
        return "verification_required"
    if any(term in text for term in ("locked", "blocked", "suspend", "заблок")):
        return "account_restricted"
    if any(term in text for term in ("rate limit", "too many", "429")):
        return "rate_limited"
    if any(term in text for term in ("region", "country", "регион")):
        return "region_issue"
    return None


def _safe_error_category(value: object) -> str:
    """Classify provider error data without exposing any of its values."""
    strings: list[str] = []

    def collect(item: object, depth: int = 0) -> None:
        if depth > 3 or len(strings) >= 16:
            return
        if isinstance(item, str):
            strings.append(item)
        elif isinstance(item, dict):
            for nested in item.values():
                collect(nested, depth + 1)
        elif isinstance(item, (list, tuple)):
            for nested in item:
                collect(nested, depth + 1)

    collect(value)
    for candidate in strings:
        category = _classify_error_text(candidate)
        if category:
            return category
    if isinstance(value, dict):
        return f"object_keys_{_safe_mapping_keys(value) or 'none'}"
    if not isinstance(value, str):
        return f"non_string_{type(value).__name__}"
    if value:
        return "unclassified_string"
    return "empty_string"


class TimedLibreLinkUp(PyLibreLinkUp):
    """PyLibreLinkUp client with bounded network timeouts for serverless runs."""

    def _call_api(self, url: str) -> dict[str, Any]:
        response = requests.get(url=url, headers=self._get_headers(), timeout=HTTP_TIMEOUT)
        try:
            response.raise_for_status()
        except requests.HTTPError as error:
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "")
                raise LLUAPIRateLimitError(
                    response_code=response.status_code,
                    message="Too many requests.",
                    retry_after=int(retry_after) if retry_after.isdigit() else None,
                ) from error
            raise
        return response.json()

    def authenticate(self) -> None:
        login_payload = self.login_args.model_dump()
        response = requests.post(
            url=f"{self.api_url}/llu/auth/login",
            headers=self._get_headers(),
            json=login_payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data", {})

        if data.get("redirect"):
            raise RedirectError(APIUrl.from_string(data["region"].upper()))

        step_type = data.get("step", {}).get("type")
        if step_type == "tou":
            raise TermsOfUseError()
        if step_type == "pp":
            raise PrivacyPolicyError()
        if step_type == "verifyEmail":
            raise EmailVerificationError()

        try:
            login = LoginResponse.model_validate(payload)
        except ValidationError as error:
            request_fields = ",".join(sorted(str(key) for key in login_payload)) or "none"
            diagnostic = (
                f"http_status={response.status_code}; request_fields={request_fields}; "
                f"email_present={bool(login_payload.get('email'))}; "
                f"password_present={bool(login_payload.get('password'))}; "
                f"response_keys={_safe_mapping_keys(payload)}; "
                f"data_type={type(data).__name__}; "
                f"api_error_category={_safe_error_category(payload.get('error'))}; "
                f"api_status_is_false={payload.get('status') is False}; "
                f"{_safe_validation_summary(error)}"
            )
            raise LoginResponseShapeError(diagnostic) from error

        self._set_token(login.data.authTicket.token)
        self._set_account_id_hash(login.data.user.id)


def normalize_timestamp(timestamp: datetime) -> str:
    """Return a stable, sortable UTC timestamp for use as the YDB primary key."""
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return (
        timestamp.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _parse_timestamp(timestamp_utc: str) -> datetime:
    normalized = timestamp_utc[:-1] + "+00:00" if timestamp_utc.endswith("Z") else timestamp_utc
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def record_from_measurement(
    measurement: object, *, include_trend: bool = False
) -> GlucoseRecord | None:
    timestamp = getattr(measurement, "timestamp")
    value_mg_dl = float(getattr(measurement, "value_in_mg_per_dl", 0) or 0)
    if value_mg_dl <= 0:
        raw_value = float(getattr(measurement, "value", 0) or 0)
        units = int(getattr(measurement, "glucose_units", 0) or 0)
        value_mg_dl = raw_value * 18.0182 if units == 1 else raw_value
    if not math.isfinite(value_mg_dl) or value_mg_dl <= 0:
        return None

    trend_value = getattr(measurement, "trend", 0) if include_trend else 0
    try:
        trend = int(trend_value)
    except (TypeError, ValueError):
        trend = 0

    return GlucoseRecord(
        timestamp_utc=normalize_timestamp(timestamp),
        value_mg_dl=value_mg_dl,
        trend=trend,
    )


def records_from_graph(response: object) -> tuple[GlucoseRecord, ...]:
    """Convert one LibreLinkUp graph response into a de-duplicated time series."""
    records: dict[str, GlucoseRecord] = {}
    for measurement in getattr(response, "history", ()):
        record = record_from_measurement(measurement)
        if record is not None:
            records[record.timestamp_utc] = record

    current = getattr(response, "current", None)
    if current is not None:
        record = record_from_measurement(current, include_trend=True)
        if record is not None:
            records[record.timestamp_utc] = record

    return tuple(records[key] for key in sorted(records))


def records_to_upsert(
    records: Iterable[GlucoseRecord],
    latest_saved_timestamp: str | None,
    *,
    overlap: timedelta = OVERLAP,
) -> tuple[GlucoseRecord, ...]:
    """Keep new records plus a short overlap to repair recent gaps or corrections."""
    ordered = tuple(sorted(records, key=lambda record: record.timestamp_utc))
    if latest_saved_timestamp is None:
        return ordered

    cutoff = _parse_timestamp(latest_saved_timestamp) - overlap
    return tuple(
        record
        for record in ordered
        if _parse_timestamp(record.timestamp_utc) >= cutoff
    )


def _authenticate_with_redirects(client: TimedLibreLinkUp) -> None:
    for _attempt in range(3):
        try:
            client.authenticate()
            return
        except RedirectError as redirect:
            client.api_url = redirect.region.value
    raise RuntimeError("LibreLinkUp kept redirecting authentication to another region.")


def _get_llu_client() -> tuple[TimedLibreLinkUp, str]:
    global _llu_client, _patient_id
    if _llu_client is not None:
        if _patient_id is None:
            raise RuntimeError("Set LLU_PATIENT_ID for the connected LibreLinkUp account.")
        return _llu_client, _patient_id

    email = os.environ.get("LLU_EMAIL", "").strip()
    password = os.environ.get("LLU_PASSWORD", "")
    if not email or not password:
        raise RuntimeError("Set LLU_EMAIL and LLU_PASSWORD through Yandex Lockbox.")

    region = APIUrl.from_string(os.environ.get("LLU_REGION", "EU2"))
    client = TimedLibreLinkUp(email=email, password=password, api_url=region)
    _authenticate_with_redirects(client)

    patients = client.get_patients()
    # Keep a warm authenticated client even on configuration errors so a
    # missing patient selection does not cause a fresh login every minute.
    _llu_client = client
    configured_patient_id = os.environ.get("LLU_PATIENT_ID", "").strip()
    patient_ids = {str(patient.patient_id) for patient in patients}

    if configured_patient_id:
        if configured_patient_id not in patient_ids:
            raise RuntimeError("LLU_PATIENT_ID was not found in the connected account.")
        patient_id = configured_patient_id
    elif len(patient_ids) == 1:
        patient_id = next(iter(patient_ids))
    elif not patient_ids:
        raise RuntimeError("No patient is connected to the LibreLinkUp account.")
    else:
        raise RuntimeError("Set LLU_PATIENT_ID because the account has multiple patients.")

    _llu_client = client
    _patient_id = patient_id
    return client, patient_id


def _read_graph(client: TimedLibreLinkUp, patient_id: str) -> object:
    try:
        with warnings.catch_warnings():
            # PyLibreLinkUp's public read() method returns current + history from
            # the same endpoint; latest() and graph() would make duplicate calls.
            warnings.simplefilter("ignore", DeprecationWarning)
            return client.read(patient_identifier=patient_id)
    except requests.HTTPError as error:
        if error.response is None or error.response.status_code != 401:
            raise
        _authenticate_with_redirects(client)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return client.read(patient_identifier=patient_id)


def _get_ydb_pool() -> Any:
    global _driver, _query_pool
    if _query_pool is not None:
        return _query_pool

    import ydb

    endpoint = os.environ.get("YDB_ENDPOINT", "").strip()
    database = os.environ.get("YDB_DATABASE", "").strip()
    if not endpoint or not database:
        raise RuntimeError("Set YDB_ENDPOINT and YDB_DATABASE for the collector.")

    driver = ydb.Driver(
        endpoint=endpoint,
        database=database,
        credentials=ydb.iam.MetadataUrlCredentials(),
    )
    driver.wait(timeout=5, fail_fast=True)
    _driver = driver
    _query_pool = ydb.QuerySessionPool(driver)
    return _query_pool


def _latest_saved_timestamp(pool: Any) -> str | None:
    import ydb

    result_sets = pool.execute_with_retries(
        f"SELECT timestamp_utc FROM {TABLE_NAME} ORDER BY timestamp_utc DESC LIMIT 1;",
        retry_settings=ydb.RetrySettings(idempotent=True),
    )
    if not result_sets or not result_sets[0].rows:
        return None
    return result_sets[0].rows[0].timestamp_utc


def _upsert_records(pool: Any, records: tuple[GlucoseRecord, ...]) -> None:
    if not records:
        return

    import ydb

    record_type = ydb.StructType()
    record_type.add_member("timestamp_utc", ydb.PrimitiveType.Utf8)
    record_type.add_member("value_mg_dl", ydb.PrimitiveType.Double)
    record_type.add_member("trend", ydb.PrimitiveType.Int32)
    rows = [
        {
            "timestamp_utc": record.timestamp_utc,
            "value_mg_dl": record.value_mg_dl,
            "trend": record.trend,
        }
        for record in records
    ]

    pool.execute_with_retries(
        """
        DECLARE $records AS List<Struct<
            timestamp_utc: Utf8,
            value_mg_dl: Double,
            trend: Int32
        >>;
        UPSERT INTO readings (timestamp_utc, value_mg_dl, trend)
        SELECT timestamp_utc, value_mg_dl, trend FROM AS_TABLE($records);
        """,
        {"$records": (rows, ydb.ListType(record_type))},
        retry_settings=ydb.RetrySettings(idempotent=True),
    )


def handler(event: object, context: object) -> dict[str, int | str]:
    """Yandex Cloud Function entrypoint for the one-minute timer trigger."""
    started_at = time.monotonic()
    try:
        client, patient_id = _get_llu_client()
        graph = _read_graph(client, patient_id)
        records = records_from_graph(graph)

        pool = _get_ydb_pool()
        latest_saved = _latest_saved_timestamp(pool)
        to_upsert = records_to_upsert(records, latest_saved)
        _upsert_records(pool, to_upsert)

        duration_ms = int((time.monotonic() - started_at) * 1000)
        LOGGER.info(
            "collector complete: graph_records=%d upserted=%d duration_ms=%d",
            len(records),
            len(to_upsert),
            duration_ms,
        )
        return {"status": "ok", "graph_records": len(records), "upserted": len(to_upsert)}
    except LLUAPIRateLimitError as error:
        LOGGER.warning("LibreLinkUp rate limit (HTTP 429); retry_after=%s", error.retry_after)
        raise RuntimeError("LibreLinkUp rate limited the collector.") from None
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else "unknown"
        LOGGER.error("LibreLinkUp HTTP request failed (status=%s)", status)
        raise RuntimeError(f"LibreLinkUp request failed (status={status}).") from None
    except LoginResponseShapeError as error:
        LOGGER.error("LibreLinkUp login response validation failed (%s)", error.safe_diagnostic)
        raise RuntimeError(
            f"LibreLinkUp login response validation failed ({error.safe_diagnostic})."
        ) from None
    except Exception as error:
        # Exceptions from requests can contain the patient's ID in their URL.
        # Log the exception type only; never place health values or identifiers in logs.
        LOGGER.error("collector failed (error_type=%s)", type(error).__name__)
        raise RuntimeError(
            f"Collector run failed (error_type={type(error).__name__}); see the sanitized log entry."
        ) from None
