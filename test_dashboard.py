"""Exercise the documented offline demo from an empty data directory."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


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
