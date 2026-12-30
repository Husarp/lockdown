// Node tests for the plain helpers of js/pages/settings_accent.js: preset check and hex reading.
// Reason: the helpers are plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";

// The plain helpers of settings_accent.js can be imported in node. Only the fill / paint / wire functions use the
// DOM.
const acc = await import("../../../src/ui/js/pages/settings_accent.js");

test("a typed hex value becomes #RRGGBB, with or without the #, in any case", () => {
  assert.equal(acc.normHex("7c4ddb"), "#7C4DDB");
  assert.equal(acc.normHex(" #2f6feb "), "#2F6FEB");
  assert.equal(acc.normHex("#DB5126"), "#DB5126");
});

test("anything that is not 6 hex digits is refused", () => {
  for (const bad of ["", "#12ZZ34", "#fff", "12345", "#1234567", "red", null, undefined]) assert.equal(acc.normHex(bad), null, String(bad));
});

test("a preset is found in any case; anything else is Custom", () => {
  const accents = { Orange: "#DB5126", Purple: "#7C4DDB" };
  assert.equal(acc.accentIsPreset("#7c4ddb", accents), true);
  assert.equal(acc.accentIsPreset("#10AA77", accents), false);
});
