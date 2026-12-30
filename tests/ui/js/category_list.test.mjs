// Node tests for the plain helpers of js/category_list.js: legend tooltips, list rows and range words.
// Reason: the helpers are plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";

// The plain helpers of category_list.js can be imported in node. Only the dialog and legend functions use the DOM.
const cl = await import("../../../src/ui/js/category_list.js");

test("a legend entry's tooltip is its name and what it is for", () => {
  assert.equal(cl.legendTitle({ name: "Video", about: "Streaming and video sites." }), "Video: Streaming and video sites.");
  assert.equal(cl.legendTitle({ name: "Reading", about: "" }), "Reading");                // (your own category)
});

test("every entry but No activity opens a list", () => {
  assert.equal(cl.listable("video"), true);
  assert.equal(cl.listable("unassigned"), true);
  assert.equal(cl.listable("idle"), false);
  assert.equal(cl.listable(""), false);
});

test("the list's words for each Screen Time range", () => {
  assert.deepEqual(["Today", "Yesterday", "7 days", "30 days"].map(cl.rangeWords),
    ["today", "yesterday", "in the last 7 days", "in the last 30 days"]);
  assert.equal(cl.rangeWords("something else"), "today");
});

test("the rows of one category come from the Apps and Websites replies, longest first", () => {
  const apps = { rows: [{ key: "vlc.exe", name: "VLC", sec: 600, cat: "video" }, { key: "code.exe", name: "Code", sec: 3000, cat: "productive" }] };
  const sites = { rows: [{ key: "youtube.com", name: "youtube.com", sec: 1800, cat: "video" }, { key: "vimeo.com", name: "vimeo.com", sec: 600, cat: "video" }] };
  const rows = cl.rowsOf("video", apps, sites);
  assert.deepEqual(rows.map((r) => [r.kind, r.key]), [["site", "youtube.com"], ["site", "vimeo.com"], ["app", "vlc.exe"]]);   // (ties: by name)
  assert.deepEqual(cl.rowsOf("games", apps, sites), []);
  assert.deepEqual(cl.rowsOf("video", { empty: true }, null), []);                     // (nothing recorded yet)
});
