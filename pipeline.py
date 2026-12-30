"""Sample one simulated asset and join it to Scotland's half-hour grid forecast."""

import argparse
import json
import math
import os
import random
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from uuid import uuid4

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
API = "https://api.carbonintensity.org.uk/regional/intensity"
NETWORK_ERRORS = (OSError, HTTPException)


def utc_text(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def half_hour(when: datetime) -> datetime:
    return when.replace(minute=30 if when.minute >= 30 else 0, second=0, microsecond=0)


def number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return float(value)


@dataclass(frozen=True)
class Settings:
    device: str
    thermal_limit: float
    grid_limit: float
    db: Path
    webhook: str
    provider: str

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(ROOT / ".env", override=False)
        device = os.getenv("DEVICE_ID", "pump-01").strip()
        thermal = number(float(os.getenv("TEMP_LIMIT_C", "75")))
        grid = number(float(os.getenv("GRID_LIMIT_G_KWH", "100")))
        provider = os.getenv("WEBHOOK_FORMAT", "slack").lower()
        webhook = os.getenv("WEBHOOK_URL", "").strip()
        if not device or grid < 0 or provider not in {"slack", "discord", "generic"}:
            raise ValueError("Check device, grid limit and webhook format in .env")
        if webhook and not webhook.startswith("https://"):
            raise ValueError("WEBHOOK_URL requires HTTPS")
        return cls(device, thermal, grid, ROOT / os.getenv("DB_PATH", "data/telemetry.sqlite3"),
                   webhook, provider)


@dataclass(frozen=True)
class Forecast:
    start: str
    end: str
    intensity: float


class NoRegionalForecast(ValueError):
    """The provider returned no forecast for the requested sample time."""


def parse_forecast(payload: dict, when: datetime) -> Forecast:
    region = payload["data"]
    if isinstance(region, dict) and region.get("data") == []:
        raise NoRegionalForecast("No regional forecast intervals returned")
    if region["regionid"] != 16:
        raise ValueError("Expected the Scotland aggregate")
    for period in region["data"]:
        start = datetime.fromisoformat(period["from"])
        end = datetime.fromisoformat(period["to"])
        if start <= when < end:
            intensity = number(period["intensity"]["forecast"])
            if intensity < 0:
                raise ValueError("Negative grid intensity")
            return Forecast(utc_text(start), utc_text(end), intensity)
    raise NoRegionalForecast("No forecast covers this reading")


def fetch_forecast(when: datetime) -> Forecast:
    start = half_hour(when)
    end = start + timedelta(minutes=30)
    url = f"{API}/{start:%Y-%m-%dT%H:%MZ}/{end:%Y-%m-%dT%H:%MZ}/regionid/16"
    with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=10) as response:
        return parse_forecast(json.load(response), when)


def simulate_sensor(rng: random.Random) -> dict[str, float]:
    return {"power_kw": round(rng.uniform(12, 58), 2),
            "temperature_c": round(rng.uniform(56, 82), 1)}


SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    sample_id TEXT PRIMARY KEY, observed_utc TEXT NOT NULL, device TEXT NOT NULL,
    source TEXT NOT NULL, power_kw REAL NOT NULL, temperature_c REAL NOT NULL,
    forecast_from_utc TEXT, forecast_to_utc TEXT, grid_g_kwh REAL, est_carbon_kg_hr REAL,
    temp_limit_c REAL NOT NULL, grid_limit_g_kwh REAL NOT NULL, breaches TEXT NOT NULL,
    grid_status TEXT NOT NULL, alert_status TEXT NOT NULL
)
"""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_alert(config: Settings, row: dict) -> None:
    message = (f"{row['device']} at {row['observed_utc']} | {row['breaches']} | "
               f"{row['temperature_c']} °C | grid {row['grid_g_kwh']} g CO₂/kWh | "
               f"sample {row['sample_id']}")
    if config.provider == "generic":
        payload = row
    else:
        key = "content" if config.provider == "discord" else "text"
        payload = {key: message}
    request = Request(config.webhook, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    with build_opener(NoRedirect()).open(request, timeout=10):
        pass


def saved_reading(db: sqlite3.Connection, sample_id: str) -> dict | None:
    result = db.execute("SELECT * FROM readings WHERE sample_id=?", (sample_id,))
    values = result.fetchone()
    if values is None:
        return None
    return dict(zip((column[0] for column in result.description), values))


def record(db: sqlite3.Connection, config: Settings, sample_id: str, when: datetime,
           sensor: dict, forecast: Forecast | None, *, demo: bool = False) -> dict:
    power = number(sensor["power_kw"])
    temp = number(sensor["temperature_c"])
    if power < 0:
        raise ValueError("Negative power draw")
    intensity = forecast.intensity if forecast else None
    breaches = []
    if temp >= config.thermal_limit:
        breaches.append("Thermal")
    if intensity is not None and intensity >= config.grid_limit:
        breaches.append("Grid carbon")
    status = "unneeded"
    if breaches:
        status = "demo" if demo else ("pending" if config.webhook else "unconfigured")
    row = dict(sample_id=sample_id, observed_utc=utc_text(when), device=config.device,
               source="demo" if demo else "NESO", power_kw=power, temperature_c=temp,
               forecast_from_utc=forecast.start if forecast else None,
               forecast_to_utc=forecast.end if forecast else None, grid_g_kwh=intensity,
               est_carbon_kg_hr=power * intensity / 1000 if intensity is not None else None,
               temp_limit_c=config.thermal_limit, grid_limit_g_kwh=config.grid_limit,
               breaches=", ".join(breaches), grid_status="available" if forecast else "unavailable",
               alert_status=status)
    columns = ", ".join(row)
    placeholders = ", ".join(f":{column}" for column in row)
    with db:
        result = db.execute(f"INSERT INTO readings ({columns}) VALUES ({placeholders}) "
                            "ON CONFLICT(sample_id) DO NOTHING", row)
    if result.rowcount == 0:
        saved = saved_reading(db, sample_id)
        if saved is None:
            raise sqlite3.DatabaseError("Conflicting reading disappeared")
        return saved
    if status == "pending":
        try:
            send_alert(config, row)
            row["alert_status"] = "sent"
        except NETWORK_ERRORS + (ValueError,):
            row["alert_status"] = "failed"
        with db:
            db.execute("UPDATE readings SET alert_status=? WHERE sample_id=?",
                       (row["alert_status"], sample_id))
    return row


def capture_reading(db: sqlite3.Connection, config: Settings, sample_id: str) -> dict:
    saved = saved_reading(db, sample_id)
    if saved is not None:
        return saved
    when = datetime.now(UTC)
    sensor = simulate_sensor(random.Random())
    try:
        forecast = fetch_forecast(when)
    except NETWORK_ERRORS + (KeyError, TypeError, ValueError) as error:
        if isinstance(error, NoRegionalForecast):
            reason = "NESO returned no Scotland forecast covering this reading"
        elif isinstance(error, NETWORK_ERRORS):
            reason = "The request to the NESO regional API failed"
        else:
            reason = "The NESO response did not contain a valid Scotland forecast"
        observed = utc_text(when)
        print(json.dumps({"event": "forecast_unavailable", "error": type(error).__name__,
                          "observed_utc": observed, "reason": reason}), file=sys.stderr)
        if os.getenv("GITHUB_ACTIONS") == "true":
            print(f"::error title=Scotland grid forecast unavailable::{reason} at {observed}.",
                  file=sys.stderr)
        forecast = None
    return record(db, config, sample_id, when, sensor, forecast)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Seed a separate offline dashboard dataset")
    mode.add_argument("--inspect-reading", nargs=2, metavar=("DATABASE", "SAMPLE_ID"),
                      help="Read one saved observation and its alert status offline")
    args = parser.parse_args()
    if args.inspect_reading:
        filename, sample_id = args.inspect_reading
        try:
            uri = Path(filename).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                row = saved_reading(db, sample_id)
        except (OSError, sqlite3.Error) as error:
            print(f"Could not inspect the telemetry database: {error}", file=sys.stderr)
            return 1
        if row is None:
            print("No reading with that sample ID", file=sys.stderr)
            return 1
        print(json.dumps(row))
        return 0
    config = Settings.load()
    path = ROOT / "data/demo.sqlite3" if args.demo else config.db
    if not args.demo and path.resolve() == (ROOT / "data/demo.sqlite3").resolve():
        raise ValueError("Reserve data/demo.sqlite3 for the offline demo")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.execute(SCHEMA)
        if args.demo:
            rng = random.Random(42)
            for index in range(48):
                when = datetime(2026, 1, 12, tzinfo=UTC) + timedelta(minutes=30 * index)
                intensity = round(80 + 60 * math.sin(index * math.pi / 24), 1)
                forecast = Forecast(utc_text(when), utc_text(when + timedelta(minutes=30)), intensity)
                record(db, config, f"demo-{config.device}-{index}", when, simulate_sensor(rng),
                       forecast, demo=True)
            print(json.dumps({"event": "demo_ready", "samples_per_device": 48, "database": str(path)}))
            return 0
        sample_id = os.environ.get("SAMPLE_ID") or str(uuid4())
        row = capture_reading(db, config, sample_id)
        print(json.dumps({"event": "reading", **row}))
        return int(row["grid_status"] != "available" or row["alert_status"] in {"failed", "pending"})


if __name__ == "__main__":
    sys.exit(main())
