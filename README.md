# Edge-to-Cloud Asset & Carbon Telemetry

## 1. Executive summary

This Scotland proof of concept estimates the electricity emissions rate of an individual asset. It pairs a simulated power and temperature reading with the NESO regional grid forecast for the same half-hour. Operators can see how quickly a machine is using electricity, how carbon-intensive that electricity is, and whether the machine has crossed its thermal limit.

## 2. The business problem

An annual electricity factor gives an operations manager little information about when to run a flexible load. Equipment logs can reveal that a pump ran hot, but an engineer may only see the record after a shift. Joining sensor and grid readings at the time of observation puts both decisions in one view.

## 3. Commercial value

- **Scheduling.** A 25 kW pump running at 100 g CO₂/kWh has an estimated emissions rate of 2.5 kg CO₂/h. At 40 g CO₂/kWh, the same load produces an estimated 1.0 kg CO₂/h. Shifting one full hour between those conditions would save an estimated 1.5 kg CO₂, assuming constant load and grid intensity.
- **Operations.** A sample at or above 75 °C or 100 g CO₂/kWh creates a breach record. Both thresholds are configurable. A combined breach generates one webhook per sample.
- **Traceability.** SQLite records the observation time, forecast interval, inputs, thresholds, result, and delivery status. A Scope 2 inventory would also need metered energy over the reporting period and the applicable accounting factors. Adding sampled rates does not give an emissions total.

## 4. Technical architecture

```text
Simulated OT gateway                         NESO Carbon Intensity API
  power (kW), temperature (°C)                 Scotland aggregate, region 16
                |                                        |
                +-------------> pipeline.py <------------+
                                    |
                         match by UTC interval
                         calculate rate and rules
                                    |
                        commit reading to SQLite
                              |             |
                         dashboard.py    webhook on breach
                         KPI, trend,     Slack / Discord /
                         reading log     generic JSON receiver
```

**Ingestion and rules.** Each live run samples one simulated asset and requests the Scotland half-hour that covers its timestamp. The rate is `power_kw × grid_g_kwh / 1000`. A zero forecast is valid. Missing, invalid or stale forecasts leave the rate blank and the run exits with an error. The sensor reading and thermal rule still reach SQLite. Grid data is provided by the National Energy System Operator under CC BY 4.0. [API specification](https://carbon-intensity.github.io/api-definitions/) · [Data licence](https://creativecommons.org/licenses/by/4.0/)

**Alerts and storage.** The pipeline saves the reading before posting a webhook with a ten-second timeout. Delivery failures stay visible in the log. A process interrupted during delivery may leave a pending status. Check the receiver using the sample ID before replaying a notification. Reusing a sample ID preserves the first record and suppresses repeat delivery. A configured generic HTTPS receiver can map the JSON fields into a ServiceNow integration.

**Dashboard.** A local Python server serves an HTML, CSS and JavaScript operations console. The operational view reads SQLite history and downloaded runner snapshots, with a separate 24-hour NESO grid series for regional context. The server caches that series for the half-hour and labels cached history during an outage. The page refreshes every minute. **Capture reading** records a fresh simulated asset observation through the ingestion pipeline, including configured alert rules. The offline demo contains 48 half-hour observations over one illustrative day. Use the chart selector to inspect asset emissions and the reading log to inspect individual records.

**API contract.** Import `postman_collection.json` in Postman and send the request. It selects the current half-hour and checks the HTTP status, content type, regional response schema, and forecast coverage.

### Run locally on Windows

From this folder, use PowerShell and Python 3.13. The project uses a local virtual environment.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item -LiteralPath .env.example -Destination .env
.\.venv\Scripts\python.exe pipeline.py --demo
.\.venv\Scripts\python.exe dashboard.py
```

Open [the local dashboard](http://127.0.0.1:8501/). Select **Offline demo** for the interview dataset. In **Reading log**, choose **Threshold breaches** to see the samples that crossed a rule. Rerunning the demo preserves existing samples for that device.

For a fresh NESO-backed sample, open a second PowerShell window in the same folder and run the first command below. Select **Operational** in the dashboard. The second command runs the regression tests.

```powershell
.\.venv\Scripts\python.exe pipeline.py
.\.venv\Scripts\python.exe -m unittest -v
```

Set `DEVICE_ID`, `TEMP_LIMIT_C`, `GRID_LIMIT_G_KWH`, and `DB_PATH` in `.env`. To enable delivery, set `WEBHOOK_URL` and choose `slack`, `discord`, or `generic` for `WEBHOOK_FORMAT`. Empty URLs leave local breach tracking active. The environment takes precedence over the file. Git ignores local credentials and databases.

### Run every six hours on GitHub

Place the project, including its `.github` folder, at the root of a repository. The workflow schedules one sample at 00:17, 06:17, 12:17 and 18:17 UTC on the default branch when Actions is enabled. GitHub can delay scheduled jobs. **Actions → Scotland asset telemetry → Run workflow** collects an additional sample on demand. Configure the webhook URL as an Actions secret and the device, thresholds and format as repository variables using the names above.

Each ephemeral runner uploads its SQLite file as a separate artifact retained for 30 days, including readings taken during a forecast outage. To combine cloud history in the dashboard, extract each run into a distinct subdirectory of `data/snapshots/`. The dashboard deduplicates by sample ID. Download snapshots before retention expires if you need a longer history. [GitHub artifact downloads](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)

## 5. Production roadmap

Replace the simulator with certified devices publishing MQTT over TLS to AWS IoT Core, with Greengrass for edge filtering. Use EventBridge to refresh regional forecasts and Lambda to join device events to the appropriate interval. Move observations and alert delivery state into PostgreSQL on Amazon RDS, and archive source events in S3 with a defined retention policy. Provide role-based reporting through Power BI or QuickSight. Metered energy, calibration records and a validated reporting method would support a move from operational estimates to formal carbon reporting.

## 6. Interview and demo script

**For an operations or sustainability director**
“Take a pump drawing 25 kilowatts. At 100 grams of CO₂ per kilowatt-hour, it would emit about 2.5 kilos of CO₂ over an hour. If the job can move to an hour at 40 grams per kilowatt-hour, the estimate falls to one kilo. Switch to the breach log and you can see when an engineer also had a temperature issue to investigate. The demo uses simulated equipment so we can walk through both decisions.”

**For a lead engineer or architect**
“I match each sensor timestamp to a Scotland forecast interval, save the inputs and rule thresholds in SQLite, then send one webhook if either threshold is crossed. If the upstream API fails, the thermal check still runs and the missing carbon estimate is visible. The same script can run on a six-hour GitHub schedule. The next step for field deployment would be authenticated device ingestion, durable storage and a retryable alert queue.”
