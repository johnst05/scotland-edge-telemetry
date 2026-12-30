import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from pipeline import NoRegionalForecast, SCHEMA, Settings, capture_reading, main, parse_forecast, record


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(SCHEMA)
        self.config = Settings("pump", 75, 100, Path("unused"), "https://example.invalid", "slack")
        self.when = datetime(2026, 1, 1, 12, tzinfo=UTC)
        self.period = {"from": "2026-01-01T12:00Z", "to": "2026-01-01T12:30Z",
                       "intensity": {"forecast": 100}}
        self.stale = {**self.period, "from": "2026-01-01T11:30Z", "to": self.period["from"]}

    def forecast(self, *periods):
        return parse_forecast({"data": {"regionid": 16, "data": periods}}, self.when)

    def sample(self, forecast, temp=75):
        return record(self.db, self.config, "one", self.when,
                      {"power_kw": 25, "temperature_c": temp}, forecast)

    @patch("pipeline.send_alert")
    def test_interval_join_units_inclusive_thresholds_and_replay(self, send):
        forecast = self.forecast(self.stale, self.period)
        row = self.sample(forecast)
        self.assertEqual(row["est_carbon_kg_hr"], 2.5)
        self.assertEqual(row["breaches"], "Thermal, Grid carbon")
        self.assertEqual(row["alert_status"], "sent")
        self.assertEqual(self.sample(forecast), row)
        self.assertEqual(self.db.execute("SELECT count(*) FROM readings").fetchone()[0], 1)
        send.assert_called_once()

    def test_invalid_or_stale_forecasts_are_rejected(self):
        for period in (self.stale, *({**self.period, "intensity": {"forecast": value}}
                                     for value in [None, -1, True, float("nan")])):
            with self.subTest(period=period), self.assertRaises(ValueError):
                self.forecast(period)

    def test_zero_is_a_valid_forecast(self):
        zero = self.forecast({**self.period, "intensity": {"forecast": 0}})
        row = self.sample(zero, temp=74.9)
        self.assertEqual(row["est_carbon_kg_hr"], 0)
        self.assertEqual(row["alert_status"], "unneeded")

    def test_inspection_and_replay_after_delivery_status_write_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "outage snapshot.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                db.execute(SCHEMA)
                db.execute("""CREATE TRIGGER interrupt_status BEFORE UPDATE OF alert_status ON readings
                              BEGIN SELECT RAISE(ABORT, 'simulated status write failure'); END""")
                with patch("pipeline.send_alert") as send, self.assertRaises(sqlite3.IntegrityError):
                    record(db, self.config, "one", self.when, {"power_kw": 25, "temperature_c": 75},
                           self.forecast(self.period))
                send.assert_called_once()
            output = io.StringIO()
            with (
                patch("sys.argv", ["pipeline.py", "--inspect-reading", str(path), "one"]),
                redirect_stdout(output),
                patch("pipeline.Settings.load", side_effect=AssertionError("Unexpected config access")),
            ):
                self.assertEqual(main(), 0)
            original = json.loads(output.getvalue())
            self.assertEqual(original["alert_status"], "pending")
            self.assertEqual(original["est_carbon_kg_hr"], 2.5)
            with (
                closing(sqlite3.connect(path)) as db,
                patch("pipeline.simulate_sensor") as sensor,
                patch("pipeline.fetch_forecast") as fetch,
                patch("pipeline.send_alert") as resend,
            ):
                self.assertEqual(capture_reading(db, self.config, "one"), original)
                sensor.assert_not_called()
                fetch.assert_not_called()
                resend.assert_not_called()

    def test_inspecting_missing_database_does_not_create_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.sqlite3"
            with patch("sys.argv", ["pipeline.py", "--inspect-reading", str(path), "one"]), redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 1)
            self.assertFalse(path.exists())

    def test_empty_regional_response_keeps_sensor_reading_and_reports_missing_coverage(self):
        payload = {"data": {"data": []}}
        with self.assertRaises(NoRegionalForecast):
            parse_forecast(payload, self.when)
        log = io.StringIO()
        with (
            patch("pipeline.fetch_forecast", side_effect=lambda when: parse_forecast(payload, when)),
            patch("pipeline.simulate_sensor", return_value={"power_kw": 25, "temperature_c": 75}),
            patch("pipeline.send_alert") as send,
            patch.dict("os.environ", GITHUB_ACTIONS="true"),
            redirect_stderr(log),
        ):
            row = capture_reading(self.db, self.config, "outage-sample")
        event, annotation = log.getvalue().splitlines()
        diagnostic = json.loads(event)
        self.assertEqual(diagnostic["error"], "NoRegionalForecast")
        self.assertEqual(diagnostic["observed_utc"], row["observed_utc"])
        self.assertIn(diagnostic["reason"], annotation)
        self.assertTrue(annotation.startswith("::error "))
        self.assertEqual(row["breaches"], "Thermal")
        send.assert_called_once()
        self.assertEqual(self.db.execute("SELECT grid_status, est_carbon_kg_hr FROM readings").fetchone(),
                         ("unavailable", None))

    @patch("pipeline.send_alert", side_effect=TimeoutError)
    def test_missing_forecast_preserves_thermal_breach_and_delivery_failure(self, send):
        row = self.sample(None)
        self.assertIsNone(row["est_carbon_kg_hr"])
        self.assertEqual(row["breaches"], "Thermal")
        self.assertEqual(row["grid_status"], "unavailable")
        self.assertEqual(self.db.execute("SELECT alert_status FROM readings").fetchone()[0], "failed")


if __name__ == "__main__":
    unittest.main()
