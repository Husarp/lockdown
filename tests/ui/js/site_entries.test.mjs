// Node tests for js/pages/blocking/site_entries.js: the website addresses in a pasted list.
import test from "node:test";
import assert from "node:assert/strict";

const se = await import("../../../src/ui/js/pages/blocking/site_entries.js");

test("a list splits on new lines, spaces, commas and semicolons", () => {
  assert.deepEqual(se.splitEntries("a.com\nb.com, c.com;d.com  e.com\r\n\n"), ["a.com", "b.com", "c.com", "d.com", "e.com"]);
  assert.deepEqual(se.splitEntries(""), []);
  assert.deepEqual(se.splitEntries(null), []);
});

test("an entry reads the way Python's normalize_host reads it", () => {
  assert.equal(se.hostOf("https://www.Reddit.com/r/x?y#z"), "reddit.com");
  assert.equal(se.hostOf("news.ycombinator.com:443"), "news.ycombinator.com");
  assert.equal(se.hostOf("www.www.example.com"), "www.example.com");
  for (const bad of ["reddit", "http://", "-a.com", "a..com", "a.c", "exa mple.com", `${"a".repeat(64)}.com`]) assert.equal(se.hostOf(bad), null, bad);
});

test("readSites sorts the entries, each one once, into add, have and bad", () => {
  const has = (h) => h === "reddit.com";
  assert.deepEqual(se.readSites("https://www.Example.com/a, news.ycombinator.com\nreddit.com hello example.com EXAMPLE.com hello", has),
    { add: ["example.com", "news.ycombinator.com"], have: ["reddit.com"], bad: ["hello"] });
  assert.deepEqual(se.readSites("", has), { add: [], have: [], bad: [] });
  assert.equal(se.MAX_NEW, 100);
});
