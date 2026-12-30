# Production readiness

The current release is a local proof of concept using a simulated sensor. GitHub runs the regression suite and an offline ingestion check on pushes and pull requests.

Use this checklist to track release evidence. Link each completed item to a passing check, repeatable procedure, or staging result. Keep the target deployment and the source of observations explicit.

| Area | Evidence required before release | Status |
| --- | --- | --- |
| Installation and CI | A clean checkout installs, passes tests, and launches the dashboard using documented commands. | [Windows and Linux CI](.github/workflows/verify.yml) exercises [offline startup over HTTP](test_dashboard.py), including the demo page, assets and all 48 readings after replay. |
| Ingestion and storage | Invalid or missing forecasts, repeated samples, concurrent requests, and recovery from storage failures have automated coverage. | [Pipeline tests](test_pipeline.py) cover forecast validation and replay. [Dashboard tests](test_dashboard.py) exercise overlapping HTTP captures, a rejected SQLite insert followed by a successful capture, and recovery after replacing unreadable snapshots. |
| Alerts | Delivery failures are observable. A tested retry or operator recovery procedure covers interruptions and ambiguous delivery. | [Offline recovery tests](test_pipeline.py) exercise a timeout and an interruption after the outbound call but before its outcome is saved. An operator can inspect the original record by ID. Replaying that ID against the same database preserves the observation and suppresses another delivery. Receiver acceptance in a deployed integration needs separate verification. |
| Service access | The intended deployment has a supported server, authentication and appropriate permissions for reading and capturing samples. Secrets and operational data stay outside public Git. | Open |
| Operations | Health and freshness checks distinguish an available service from stale data. Operators can diagnose outages and verify recovery. | [Grid history tests](test_dashboard.py) cover forecast outages and recovery. [Asset condition tests](test_asset_condition.mjs) verify that operational readings over six hours old lose their current-condition indicator and that a fresh capture restores it. The historical offline demo retains the condition at observation time. |
| Releases and recovery | The documented deployment is repeatable. Backup, restore and rollback have been exercised using representative data. | Open |
| Staging acceptance | The deployment owner identifies the target and acceptance criteria. An end-to-end staging run verifies ingestion, UI, alerts and recovery with the intended data source. | Needs deployment target |

For a field pilot, include an authenticated device feed and verify measurement units and timestamps against the equipment. For a hosted simulator, label simulated observations throughout. Record the tested scope and remaining limitations in the release notes.

### Investigating a failed scheduled sample

Open the failed run and check the forecast annotation for the UTC sample time. An empty regional response means NESO supplied no intensity for that observation. A request failure or an invalid regional response has a separate diagnostic. If the artifact upload succeeded, the SQLite file contains the sensor observation and any thermal breach. A missing forecast leaves both grid intensity and emissions rate blank.

Check the next scheduled run for a valid forecast and a saved reading. A manual rerun samples the asset at a new time. The [offline regression test](test_pipeline.py) exercises the empty regional response seen in a [failed sampling run](https://github.com/johnst05/scotland-edge-telemetry/actions/runs/50936135840).

### Investigating an uncertain webhook delivery

Copy the sample ID from the reading log or workflow output. Inspect the local database or the extracted SQLite artifact with the project's Python environment:

```powershell
.\.venv\Scripts\python.exe pipeline.py --inspect-reading data/telemetry.sqlite3 SAMPLE_ID
```

The command opens the file read-only and prints the saved observation. A successful lookup confirms that the observation exists. `pending` can mean the worker stopped before the request or after the receiver accepted it. A timeout can also leave delivery uncertain when the status reads `failed`.

If a receiver was configured, search its delivery history for the same sample ID. If you find it, retain that receipt with the incident. If the receiver confirms the alert is absent, use the team's normal delivery recovery process and include the original ID. If its history is inconclusive, keep the outcome unresolved to avoid duplicate notifications. Scheduled reruns generate a new observation and ID.
