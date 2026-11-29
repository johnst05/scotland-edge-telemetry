import sqlite3
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from pipeline import SCHEMA, Settings, parse_forecast, record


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

    @patch("pipeline.send_alert", side_effect=TimeoutError)
    def test_missing_forecast_preserves_thermal_breach_and_delivery_failure(self, send):
        row = self.sample(None)
        self.assertIsNone(row["est_carbon_kg_hr"])
        self.assertEqual(row["breaches"], "Thermal")
        self.assertEqual(row["grid_status"], "unavailable")
        self.assertEqual(self.db.execute("SELECT alert_status FROM readings").fetchone()[0], "failed")


if __name__ == "__main__":
    unittest.main()
