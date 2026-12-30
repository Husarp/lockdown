// Node tests for js/searchcap.js and the cap box of js/pages/settings_search.js.
// Reason: the line with the left out matches and the box value are plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";
import { moreOf, moreText } from "../../../src/ui/js/searchcap.js";
import { capValue } from "../../../src/ui/js/pages/settings_search.js";

test("the line that says how many matches a cap left out", () => {
  assert.equal(moreText(0), "");
  assert.equal(moreText(undefined), "");
  assert.equal(moreText(1), "1 more match not shown. Typing more narrows the list.");
  assert.equal(moreText(12), "12 more matches not shown. Typing more narrows the list.");
  assert.equal(moreText(12, false), "12 more matches not shown. Typing narrows the list.");
});

test("an answer's more is a count or a count per kind", () => {
  assert.equal(moreOf({ more: 3 }), 3);
  assert.equal(moreOf({ more: { items: 1, apps: 2, sites: 4 } }), 7);
  assert.equal(moreOf({ more: { items: 0, apps: 0, sites: 0 } }), 0);
  assert.equal(moreOf({}), 0);
  assert.equal(moreOf(null), 0);
});

test("a cap box sends a whole number, or its text for Python to refuse", () => {
  assert.equal(capValue("8"), 8);
  assert.equal(capValue(" 60 "), 60);
  assert.equal(capValue("0"), 0);
  assert.equal(capValue("100000"), 100000);
  assert.equal(capValue("abc"), "abc");
  assert.equal(capValue("-1"), "-1");
  assert.equal(capValue("1234567"), "1234567");
  assert.equal(capValue(null), "");
});
