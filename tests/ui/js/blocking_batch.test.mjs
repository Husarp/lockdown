// Tests for the plain helpers of js/pages/blocking/batch.js (page side: tests/ui/test_page_blocking_batch.py).
// Reason: the pickable rows and the range of a Shift + click decide the rows of a batch.
// Defines: node tests only.
import test from "node:test";
import assert from "node:assert/strict";
import { doneText, rangeTargets, selKey, targetOf } from "../../../src/ui/js/pages/blocking/batch.js";

const rows = [
  { k: "item", e: { id: 1, name: "X" } },
  { k: "ghead", e: { id: 7, name: "Fun" } },
  { k: "member", e: { id: 2, name: "Reddit" } },
  { k: "member", e: { id: 3, name: "Twitch" } },
  { k: "dhead", n: 2 },
  { k: "drow", e: { t: "item", id: 4, name: "Steam" } },
  { k: "drow", e: { t: "group", id: 8, name: "Old" } },
];

test("every row but the Disabled heading can be picked, as an item or a group", () => {
  assert.deepEqual(rows.map((r) => (targetOf(r) ? selKey(targetOf(r)) : null)),
    ["item:1", "group:7", "item:2", "item:3", null, "item:4", "group:8"]);
});

test("a range covers the pickable rows between both ends in either direction", () => {
  assert.deepEqual([...rangeTargets(rows, 2, 6).keys()], ["item:2", "item:3", "item:4", "group:8"]);
  assert.deepEqual([...rangeTargets(rows, 6, 2).keys()], ["item:2", "item:3", "item:4", "group:8"]);
  assert.deepEqual([...rangeTargets(rows, 4, 4).keys()], []);
});

test("an item in 2 groups has 1 key", () => {
  const twice = [{ k: "member", e: { id: 5, name: "A" } }, { k: "member", e: { id: 5, name: "A" } }];
  assert.equal(rangeTargets(twice, 0, 1).size, 1);
});

test("the notice says how many and what happened", () => {
  assert.equal(doneText("disable", 3), "3 disabled");
  assert.equal(doneText("enable", 1), "1 enabled");
  assert.equal(doneText("remove", 2), "2 removed");
  assert.equal(doneText("move", 2, "Fun"), "2 moved to Fun");
});
