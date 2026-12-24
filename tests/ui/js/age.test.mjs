import test from "node:test";
import assert from "node:assert/strict";
import { age, oldBadge } from "../../../src/ui/js/age.js";

test("the age of a request turns old at three hours", () => {
  const at = (minutes) => age("2026-12-24T10:00:00+00:00", Date.parse("2026-12-24T10:00:00Z") + minutes * 60_000);
  assert.deepEqual([-5, 0, 1, 59, 60, 179].map((m) => at(m).text), ["now", "now", "1 min ago", "59 min ago", "1 hour ago", "2 hours ago"]);
  assert.ok(![-5, 0, 1, 59, 60, 179].some((m) => at(m).old));
  assert.deepEqual([180, 47 * 60, 48 * 60].map(at), [
    { text: "3 hours old", old: true }, { text: "47 hours old", old: true }, { text: "2 days old", old: true }]);
  assert.equal(age("nonsense").text, "now");
  assert.equal(oldBadge(new Date().toISOString()), "");
});
