// Node test for js/pages/blocking/add_group.js: the Group button's text.
// Reason: the label is plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";

const { groupLabel } = await import("../../../src/ui/js/pages/blocking/add_group.js");

test("the Group button names the picked group, or says No group", () => {
  assert.equal(groupLabel(null), "No group");
  assert.equal(groupLabel({ id: 3, name: "Fun" }), "Fun");
});
