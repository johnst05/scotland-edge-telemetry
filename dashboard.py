"""Local, read-only operations console for the Scotland telemetry project."""
import argparse
import json
import mimetypes
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from uuid import uuid4

from pipeline import API, NETWORK_ERRORS, ROOT, SCHEMA, Settings, capture_reading, half_hour, number, utc_text

WEB = ROOT / "web"
CACHE = ROOT / "data/grid-window.json"
ASSETS = {"/": "index.html", "/app.js": "app.js", "/app.css": "app.css",
          "/asset-condition.mjs": "asset-condition.mjs"}
grid_lock = Lock()
capture_lock = Lock()
retry_at = 0.0


def readings(demo: bool) -> dict:
    config = Settings.load()
    snapshots = ROOT / "data/snapshots"
    paths = [ROOT / "data/demo.sqlite3"] if demo else [
        config.db, *sorted(snapshots.rglob("*.sqlite3"))]
    unique = {}
    unreadable = []
    for path in paths:
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute("""
                    SELECT sample_id, observed_utc, device, source, power_kw, temperature_c,
                           forecast_from_utc, forecast_to_utc, grid_g_kwh, est_carbon_kg_hr,
                           temp_limit_c, grid_limit_g_kwh, breaches, grid_status, alert_status
                    FROM readings
                """).fetchall()
        except sqlite3.Error:
            unreadable.append(path.relative_to(snapshots).as_posix()
                              if path.is_relative_to(snapshots) else path.name)
            continue
        for row in rows:
            unique.setdefault(row["sample_id"], dict(row))
    return {"readings": sorted(unique.values(), key=lambda r: (r["observed_utc"], r["sample_id"])),
            "unreadable": unreadable}


def read_grid_cache() -> dict:
    try:
        saved = json.loads(CACHE.read_text(encoding="utf-8"))
        start, end, fetched = (datetime.fromisoformat(saved[key]) for key in ("start", "end", "fetched"))
        if fetched.tzinfo is None or end - start != timedelta(days=1) or not saved["points"]:
            return {}
        previous = None
        for stamp, value in saved["points"]:
            when = datetime.fromisoformat(stamp)
            if (when.tzinfo is None or not start <= when < end or number(value) < 0
                    or (previous is not None and when <= previous)):
                return {}
            previous = when
        return saved
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return {}


def grid_window() -> dict:
    global retry_at
    with grid_lock:
        now = datetime.now(UTC)
        end = half_hour(now) + timedelta(minutes=30)
        start = end - timedelta(days=1)
        saved = read_grid_cache()
        if saved.get("end") == utc_text(end):
            return {**saved, "status": "available"}
        if monotonic() >= retry_at:
            try:
                url = f"{API}/{start:%Y-%m-%dT%H:%MZ}/{end:%Y-%m-%dT%H:%MZ}/regionid/16"
                with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=8) as res:
                    region = json.load(res)["data"]
                if region["regionid"] != 16:
                    raise ValueError("Unexpected region")
                periods = {}
                for period in region["data"]:
                    stamp = datetime.fromisoformat(period["from"])
                    if start <= stamp < end and period["intensity"]["forecast"] is not None:
                        value = number(period["intensity"]["forecast"])
                        if value >= 0:
                            periods[utc_text(stamp)] = value
                if not periods:
                    raise ValueError("Empty grid window")
                result = {"start": utc_text(start), "end": utc_text(end), "fetched": utc_text(now),
                          "points": sorted(periods.items())}
            except NETWORK_ERRORS + (TypeError, KeyError, ValueError):
                retry_at = monotonic() + 60
            else:
                try:
                    CACHE.parent.mkdir(parents=True, exist_ok=True)
                    temp = CACHE.with_suffix(".tmp")
                    temp.write_text(json.dumps(result), encoding="utf-8")
                    temp.replace(CACHE)
                except OSError:
                    # A local cache failure does not invalidate the upstream response.
                    pass
                return {**result, "status": "available"}
        return {**saved, "status": "cached" if saved else "unavailable"}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/api/capture":
            self.send_error(404)
            return
        port = self.server.server_port
        origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if (self.headers.get("Origin") not in origins or
                self.headers.get("X-Telemetry-Action") != "capture"):
            self.send_error(403)
            return
        if not capture_lock.acquire(blocking=False):
            self.send_error(409, "Capture in progress")
            return
        try:
            config = Settings.load()
            if config.db.resolve() == (ROOT / "data/demo.sqlite3").resolve():
                raise ValueError("Demo database is reserved")
            config.db.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(config.db, timeout=15)) as db:
                db.execute(SCHEMA)
                row = capture_reading(db, config, str(uuid4()))
            body = json.dumps(row).encode()
        except (sqlite3.Error, OSError, ValueError):
            self.send_error(500, "Could not save reading")
            return
        finally:
            capture_lock.release()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ASSETS:
            file = WEB / ASSETS[path]
            body = file.read_bytes()
            if file.suffix in (".js", ".mjs"):
                content_type = "text/javascript"
            else:
                content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        elif path in ("/api/operational", "/api/demo", "/api/grid"):
            data = grid_window() if path == "/api/grid" else readings(path == "/api/demo")
            body = json.dumps(data).encode()
            content_type = "application/json"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8501)
    port = parser.parse_args().port
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Scotland Asset Telemetry is running at http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
