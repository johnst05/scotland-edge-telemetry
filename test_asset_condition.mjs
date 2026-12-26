import assert from "node:assert/strict";
import test from "node:test";
import {assetCondition} from "./web/asset-condition.mjs";

const reading = {observed_utc: "2026-01-12T23:30:00Z", breaches: "", grid_status: "available"};
const sixHoursLater = Date.parse("2026-01-13T05:30:00Z");

test("an operational reading ages out after one sampling interval", () => {
  assert.equal(assetCondition(reading, false, sixHoursLater).state, "ok");
  assert.deepEqual(assetCondition(reading, false, sixHoursLater + 1),
    {label: "Reading over 6 hours old", state: ""});
  const next = {...reading, observed_utc: "2026-01-13T05:30:01Z", breaches: "Thermal"};
  assert.equal(assetCondition(next, false, sixHoursLater + 1000).state, "breach");
});

test("historical demo conditions are evaluated at the observation", () => {
  assert.equal(assetCondition(reading, true, sixHoursLater + 1).state, "ok");
  assert.equal(assetCondition({...reading, breaches: "Thermal"}, true, sixHoursLater + 1).state, "breach");
});

test("missing readings and invalid or future timestamps have no healthy indicator", () => {
  assert.equal(assetCondition(null, false, sixHoursLater).label, "Awaiting a reading");
  for (const observed_utc of ["invalid", "2026-01-13T06:00:00Z"]) {
    assert.deepEqual(assetCondition({...reading, observed_utc}, false, sixHoursLater),
      {label: "Check reading timestamp", state: ""});
  }
});
