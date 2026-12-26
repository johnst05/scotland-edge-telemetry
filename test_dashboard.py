"""Exercise the documented offline demo from an empty data directory."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener

import dashboard
from pipeline import SCHEMA, Settings


class GridWindowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.cache = Path(directory) / "grid-window.json"
        self.enterContext(patch.object(dashboard, "CACHE", self.cache))
        self.enterContext(patch.object(dashboard, "retry_at", 0))
        self.fetch = self.enterContext(patch.object(dashboard, "urlopen"))
        self.clock = self.enterContext(patch.object(dashboard, "datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2026, 1, 1, 12, tzinfo=UTC)
        self.timer = self.enterContext(patch.object(dashboard, "monotonic", return_value=100))

    def upstream(self, start):
        period = {"from": start, "intensity": {"forecast": 0}}
        response = {"data": {"regionid": 16, "data": [period]}}
        return BytesIO(json.dumps(response).encode())

    def test_cached_forecast_during_outage_and_recovery(self):
        self.fetch.side_effect = [self.upstream("2026-01-01T12:00Z"), TimeoutError(),
                                  self.upstream("2026-01-01T12:30Z")]
        fresh = dashboard.grid_window()
        self.assertEqual(fresh["status"], "available")
        self.assertEqual(dashboard.grid_window()["status"], "available")
        self.fetch.assert_called_once()
        self.clock.now.return_value = datetime(2026, 1, 1, 12, 30, tzinfo=UTC)
        for _ in range(2):
            cached = dashboard.grid_window()
            self.assertEqual(cached["status"], "cached")
            self.assertEqual(cached["fetched"], fresh["fetched"])
            self.assertEqual(cached["points"], [["2026-01-01T12:00:00Z", 0.0]])
        self.assertEqual(self.fetch.call_count, 2)
        self.timer.return_value += 61
        recovered = dashboard.grid_window()
        self.assertEqual(recovered["status"], "available")
        self.assertEqual(recovered["fetched"], "2026-01-01T12:30:00Z")
        self.assertEqual(recovered["points"], [("2026-01-01T12:30:00Z", 0.0)])

    def test_unusable_cache_is_never_reported_as_current(self):
        self.fetch.side_effect = TimeoutError()
        for saved in ("null", "[]", "{", '{"end":"2026-01-01T12:30:00Z"}'):
            with self.subTest(saved=saved):
                self.cache.write_text(saved, encoding="utf-8")
                self.assertEqual(dashboard.grid_window(), {"status": "unavailable"})

    def test_valid_forecast_survives_cache_write_failure(self):
        self.fetch.return_value = self.upstream("2026-01-01T12:00Z")
        with patch.object(Path, "replace", side_effect=PermissionError()):
            fresh = dashboard.grid_window()
        self.assertEqual(fresh["status"], "available")
        self.assertEqual(fresh["points"], [("2026-01-01T12:00:00Z", 0.0)])


class CaptureTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "telemetry.sqlite3"
        config = Settings("test-pump", 75, 100, self.path, "", "slack")
        self.enterContext(patch.object(Settings, "load", return_value=config))
        self.forecast = self.enterContext(patch("pipeline.fetch_forecast", return_value=None))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler))
        self.port = server.server_port
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def capture(self):
        origin = f"http://127.0.0.1:{self.port}"
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=10)) as client:
            client.request("POST", "/api/capture", headers={
                "Origin": origin, "X-Telemetry-Action": "capture"})
            response = client.getresponse()
            return response.status, response.read()

    def test_overlapping_capture_saves_one_reading(self):
        started, release = Event(), Event()

        def wait_for_second_request(when):
            started.set()
            if not release.wait(timeout=10):
                raise AssertionError("Capture was never released")

        self.forecast.side_effect = wait_for_second_request
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.capture)
            try:
                self.assertTrue(started.wait(timeout=10))
                self.assertEqual(self.capture()[0], 409)
            finally:
                release.set()
            status, body = first.result(timeout=10)
        self.assertEqual(status, 201)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT sample_id FROM readings").fetchall(),
                             [(json.loads(body)["sample_id"],)])
        self.forecast.assert_called_once()

    def test_failed_insert_preserves_history_and_next_capture_succeeds(self):
        status, before = self.capture()
        self.assertEqual(status, 201)
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("""CREATE TRIGGER reject_insert BEFORE INSERT ON readings
                              BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END""")
            self.assertEqual(self.capture()[0], 500)
            saved_id = json.loads(before)["sample_id"]
            self.assertEqual(db.execute("SELECT sample_id FROM readings").fetchall(), [(saved_id,)])
            with db:
                db.execute("DROP TRIGGER reject_insert")
            status, after = self.capture()
            self.assertEqual(status, 201)
            new_id = json.loads(after)["sample_id"]
            self.assertNotEqual(saved_id, new_id)
            self.assertCountEqual(db.execute("SELECT sample_id FROM readings").fetchall(),
                                  [(saved_id,), (new_id,)])


class SnapshotTests(unittest.TestCase):
    def test_good_readings_survive_invalid_snapshots_and_recover_on_next_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshots = root / "data/snapshots"
            snapshot = snapshots / "run-2/telemetry.sqlite3"
            snapshot.parent.mkdir(parents=True)
            primary = root / "data/telemetry.sqlite3"
            with closing(sqlite3.connect(primary)) as db, db:
                db.execute(SCHEMA)
                db.execute("""INSERT INTO readings VALUES
                    ('local', '2026-01-01T00:00:00Z', 'pump', 'demo', 1, 60,
                     NULL, NULL, NULL, NULL, 75, 100, '', 'unavailable', 'unneeded')""")
            with closing(sqlite3.connect(snapshot)) as db, db:
                db.execute("CREATE TABLE readings (sample_id TEXT)")
                db.execute("INSERT INTO readings VALUES ('incomplete')")
            damaged = snapshots / "run-3/telemetry.sqlite3"
            damaged.parent.mkdir()
            damaged.write_bytes(b"incomplete SQLite download")

            with patch.object(dashboard, "ROOT", root), patch.object(dashboard.Settings, "load") as config:
                config.return_value.db = primary
                result = dashboard.readings(False)
                self.assertEqual([r["sample_id"] for r in result["readings"]], ["local"])
                self.assertEqual(result["unreadable"], ["run-2/telemetry.sqlite3", "run-3/telemetry.sqlite3"])

                # Replace the incomplete download with a valid snapshot overlapping local history.
                shutil.copyfile(primary, snapshot)
                with closing(sqlite3.connect(snapshot)) as db, db:
                    db.execute("UPDATE readings SET sample_id='earlier', observed_utc='2025-12-31T23:30:00Z'")
                shutil.copyfile(primary, damaged)
                result = dashboard.readings(False)
                self.assertEqual([r["sample_id"] for r in result["readings"]], ["earlier", "local"])
                self.assertEqual(result["unreadable"], [])

class DashboardStartupTests(unittest.TestCase):
    def test_offline_demo_launch_and_replay(self):
        source = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            for name in ("pipeline.py", "dashboard.py"):
                shutil.copyfile(source / name, project / name)
            shutil.copytree(source / "web", project / "web")
            shutil.copyfile(source / ".env.example", project / ".env")
            env = os.environ.copy()
            for key in ("DEVICE_ID", "TEMP_LIMIT_C", "GRID_LIMIT_G_KWH", "DB_PATH",
                        "WEBHOOK_FORMAT", "WEBHOOK_URL"):
                env.pop(key, None)

            for _ in range(2):
                subprocess.run([sys.executable, "pipeline.py", "--demo"], cwd=project,
                               env=env, check=True, timeout=20, stdout=subprocess.DEVNULL)

            with subprocess.Popen([sys.executable, "dashboard.py", "--port", "0"], cwd=project,
                                  env=env, stdout=subprocess.PIPE, text=True) as server:
                try:
                    banner = server.stdout.readline().strip()
                    self.assertRegex(banner, r"http://127\.0\.0\.1:[1-9][0-9]*/$")
                    base = banner.split()[-1]
                    local = build_opener(ProxyHandler({}))
                    for route, marker in (("?dataset=demo", b"Operations overview"),
                                          ("app.js", b"/api/demo"), ("app.css", b".metrics"),
                                          ("asset-condition.mjs", b"export function assetCondition")):
                        with local.open(base + route, timeout=5) as response:
                            if route.endswith((".js", ".mjs")):
                                self.assertEqual(response.headers.get_content_type(), "text/javascript")
                            self.assertIn(marker, response.read())
                    with local.open(base + "api/demo", timeout=5) as response:
                        payload = json.load(response)
                    rows = payload["readings"]
                    self.assertEqual(payload["unreadable"], [])
                    self.assertEqual(len(rows), 48)
                    self.assertEqual(len({r["sample_id"] for r in rows}), 48)
                    self.assertTrue(all(r["source"] == "demo" for r in rows))
                    with local.open(base + "api/operational", timeout=5) as response:
                        self.assertEqual(json.load(response)["readings"], [])
                finally:
                    server.terminate()
                    server.wait(timeout=10)
