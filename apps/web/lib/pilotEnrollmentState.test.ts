import assert from "node:assert/strict";
import test from "node:test";

import {
  pilotEnrollmentLoadFailed,
  pilotEnrollmentLoadSucceeded,
} from "./pilotEnrollmentState.ts";

test("pilot enrollment keeps an empty successful response distinct", () => {
  assert.deepEqual(pilotEnrollmentLoadSucceeded([]), { rows: [], error: "" });
});

test("pilot enrollment surfaces API failures instead of an empty state", () => {
  assert.deepEqual(pilotEnrollmentLoadFailed(new Error("API unavailable")), {
    rows: [],
    error: "API unavailable",
  });
  assert.equal(
    pilotEnrollmentLoadFailed("network failure").error,
    "Pilot enrollment state is unavailable.",
  );
});
