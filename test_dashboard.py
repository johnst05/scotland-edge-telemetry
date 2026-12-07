"""Exercise the documented offline demo from an empty data directory."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener

import dashboard
from pipeline import SCHEMA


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
                                          ("app.js", b"/api/demo"), ("app.css", b".metrics")):
                        with local.open(base + route, timeout=5) as response:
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
