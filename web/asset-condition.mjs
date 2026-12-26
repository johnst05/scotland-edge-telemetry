const samplingIntervalMs = 6 * 60 * 60 * 1000;

export function assetCondition(reading, demo, now = Date.now()) {
  if (!reading) return {label: "Awaiting a reading", state: ""};
  if (!demo) {
    const age = now - Date.parse(reading.observed_utc);
    if (!Number.isFinite(age) || age < 0) return {label: "Check reading timestamp", state: ""};
    if (age > samplingIntervalMs) return {label: "Reading over 6 hours old", state: ""};
  }
  if (reading.breaches) return {label: reading.breaches + " breach", state: "breach"};
  if (reading.grid_status === "available") return {label: "Within limits", state: "ok"};
  return {label: "Grid unavailable", state: ""};
}
