from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pylibrelinkup import APIUrl
from main import (
    GlucoseRecord,
    LoginResponseShapeError,
    TimedLibreLinkUp,
    normalize_timestamp,
    record_from_measurement,
    records_from_graph,
    records_to_upsert,
)


class CollectorDataTests(unittest.TestCase):
    @patch("main.requests.post")
    def test_login_sends_email_and_password_fields_without_logging_values(
        self, post: Mock
    ) -> None:
        response = Mock(status_code=200)
        response.json.return_value = {
            "error": {"message": "fake account invalid password rejection detail"},
            "status": False,
        }
        post.return_value = response
        client = TimedLibreLinkUp(
            email="person@example.test",
            password="fake-test-password",
            api_url=APIUrl.from_string("EU2"),
        )

        with self.assertRaises(LoginResponseShapeError) as raised:
            client.authenticate()

        request = post.call_args.kwargs
        self.assertEqual(
            request["json"],
            {"email": "person@example.test", "password": "fake-test-password"},
        )
        self.assertTrue(request["url"].endswith("/llu/auth/login"))
        self.assertIn("request_fields=email,password", raised.exception.safe_diagnostic)
        self.assertIn("email_present=True", raised.exception.safe_diagnostic)
        self.assertIn("password_present=True", raised.exception.safe_diagnostic)
        self.assertIn("response_keys=error,status", raised.exception.safe_diagnostic)
        self.assertIn("data_type=dict", raised.exception.safe_diagnostic)
        self.assertIn("api_error_category=credential_rejection", raised.exception.safe_diagnostic)
        self.assertIn("api_status_is_false=True", raised.exception.safe_diagnostic)
        self.assertNotIn("fake-test-password", raised.exception.safe_diagnostic)
        self.assertNotIn("fake account invalid password rejection detail", raised.exception.safe_diagnostic)

    def test_normalize_timestamp_converts_to_utc_and_sorts(self) -> None:
        timestamp = datetime(2026, 12, 19, 12, 30, tzinfo=timezone(timedelta(hours=3)))

        self.assertEqual(normalize_timestamp(timestamp), "2026-12-19T09:30:00.000000Z")

    def test_record_from_measurement_converts_mmol_to_mg_dl(self) -> None:
        measurement = SimpleNamespace(
            timestamp=datetime(2026, 12, 19, 9, tzinfo=timezone.utc),
            value_in_mg_per_dl=0,
            value=5.5,
            glucose_units=1,
            trend=2,
        )

        record = record_from_measurement(measurement, include_trend=True)

        self.assertAlmostEqual(record.value_mg_dl, 99.1001)
        self.assertEqual(record.trend, 2)

    def test_graph_ignores_invalid_zero_reading(self) -> None:
        measurement = SimpleNamespace(
            timestamp=datetime(2026, 12, 19, 9, tzinfo=timezone.utc),
            value_in_mg_per_dl=0,
            value=0,
            glucose_units=0,
        )

        self.assertEqual(
            records_from_graph(SimpleNamespace(history=[measurement], current=None)),
            (),
        )

    def test_graph_uses_current_trend_and_deduplicates_timestamp(self) -> None:
        timestamp = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
        history = SimpleNamespace(
            timestamp=timestamp,
            value_in_mg_per_dl=110,
            value=110,
            glucose_units=0,
        )
        current = SimpleNamespace(
            timestamp=timestamp,
            value_in_mg_per_dl=112,
            value=112,
            glucose_units=0,
            trend=3,
        )

        records = records_from_graph(SimpleNamespace(history=[history], current=current))

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].value_mg_dl, 112)
        self.assertEqual(records[0].trend, 3)

    def test_upsert_selection_includes_new_data_and_recent_overlap(self) -> None:
        cursor = "2026-12-19T09:30:00.000000Z"
        records = tuple(
            GlucoseRecord(f"2026-12-19T09:{minute:02d}:00.000000Z", 100 + minute)
            for minute in (0, 15, 20, 25, 30, 35)
        )

        selected = records_to_upsert(records, cursor, overlap=timedelta(minutes=10))

        self.assertEqual(
            [record.timestamp_utc for record in selected],
            [
                "2026-12-19T09:20:00.000000Z",
                "2026-12-19T09:25:00.000000Z",
                "2026-12-19T09:30:00.000000Z",
                "2026-12-19T09:35:00.000000Z",
            ],
        )

    def test_first_run_backfills_all_available_graph_records(self) -> None:
        records = (
            GlucoseRecord("2026-12-19T09:25:00.000000Z", 100),
            GlucoseRecord("2026-12-19T09:30:00.000000Z", 105),
        )

        self.assertEqual(records_to_upsert(records, None), records)


if __name__ == "__main__":
    unittest.main()
