// The week view of the By time editor (src/ui/js/rules/weekview.js): which pieces of which day rows a window covers.
import test from "node:test";
import assert from "node:assert/strict";
import { DAY_SHORT, segmentsOf } from "../../../src/ui/js/rules/weekview.js";

const w = (days, start, end) => ({ days, start, end });

test("a daytime window is one piece on each of its days", () => {
  assert.deepEqual(segmentsOf([w([0, 4], "09:00", "17:30")]), [
    { w: 0, d: 0, a: 540, b: 1050 }, { w: 0, d: 4, a: 540, b: 1050 }]);
});

test("an overnight window goes on in the next day's row, Sunday's in Monday's", () => {
  assert.deepEqual(segmentsOf([w([6], "22:00", "07:00")]), [{ w: 0, d: 6, a: 1320, b: 1440 }, { w: 0, d: 0, a: 0, b: 420 }]);
  assert.deepEqual(segmentsOf([w([2], "17:00", "00:00")]), [{ w: 0, d: 2, a: 1020, b: 1440 }]);     // ends at midnight
});

test("all day is the whole row, and equal times are 24 hours from the start", () => {
  assert.deepEqual(segmentsOf([w([1], "00:00", "00:00")]), [{ w: 0, d: 1, a: 0, b: 1440 }]);
  assert.deepEqual(segmentsOf([w([1], "09:00", "09:00")]), [{ w: 0, d: 1, a: 540, b: 1440 }, { w: 0, d: 2, a: 0, b: 540 }]);
});

test("each piece names its window, and a half-typed time shows nothing", () => {
  const pieces = segmentsOf([w([0], "09:00", "17:00"), w([0], "1:", "17:00"), w([5], "10:00", "14:00")]);
  assert.deepEqual(pieces.map((p) => [p.w, p.d]), [[0, 0], [2, 5]]);
  assert.deepEqual(segmentsOf([w([], "09:00", "17:00")]), []);
  assert.deepEqual(DAY_SHORT, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]);
});
