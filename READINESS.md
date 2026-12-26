# Production readiness

The current release is a local proof of concept using a simulated sensor. GitHub runs the regression suite and an offline ingestion check on pushes and pull requests.

Use this checklist to track release evidence. Link each completed item to a passing check, repeatable procedure, or staging result. Keep the target deployment and the source of observations explicit.

| Area | Evidence required before release | Status |
| --- | --- | --- |
| Installation and CI | A clean checkout installs, passes tests, and launches the dashboard using documented commands. | [Windows and Linux CI](.github/workflows/verify.yml) exercises [offline startup over HTTP](test_dashboard.py), including the demo page, assets and all 48 readings after replay. |
| Ingestion and storage | Invalid or missing forecasts, repeated samples, concurrent requests, and recovery from storage failures have automated coverage. | [Pipeline tests](test_pipeline.py) cover forecast validation and replay. [Dashboard tests](test_dashboard.py) exercise overlapping HTTP captures, a rejected SQLite insert followed by a successful capture, and recovery after replacing unreadable snapshots. |
| Alerts | Delivery failures are observable. A tested retry or operator recovery procedure covers interruptions and ambiguous delivery. | Open |
| Service access | The intended deployment has a supported server, authentication and appropriate permissions for reading and capturing samples. Secrets and operational data stay outside public Git. | Open |
| Operations | Health and freshness checks distinguish an available service from stale data. Operators can diagnose outages and verify recovery. | [Grid history tests](test_dashboard.py) cover forecast outages and recovery. [Asset condition tests](test_asset_condition.mjs) verify that operational readings over six hours old lose their current-condition indicator and that a fresh capture restores it. The historical offline demo retains the condition at observation time. |
| Releases and recovery | The documented deployment is repeatable. Backup, restore and rollback have been exercised using representative data. | Open |
| Staging acceptance | The deployment owner identifies the target and acceptance criteria. An end-to-end staging run verifies ingestion, UI, alerts and recovery with the intended data source. | Needs deployment target |

For a field pilot, include an authenticated device feed and verify measurement units and timestamps against the equipment. For a hosted simulator, label simulated observations throughout. Record the tested scope and remaining limitations in the release notes.

### Investigating a failed scheduled sample

Open the failed run and check the forecast annotation for the UTC sample time. An empty regional response means NESO supplied no intensity for that observation. A request failure or an invalid regional response has a separate diagnostic. If the artifact upload succeeded, the SQLite file contains the sensor observation and any thermal breach. A missing forecast leaves both grid intensity and emissions rate blank.

Check the next scheduled run for a valid forecast and a saved reading. A manual rerun samples the asset at a new time. The [offline regression test](test_pipeline.py) exercises the empty regional response seen in a [failed sampling run](https://github.com/johnst05/scotland-edge-telemetry/actions/runs/50936135840).
