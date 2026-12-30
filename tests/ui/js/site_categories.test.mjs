// Node tests for categories of the built-in site list in the suggestions, the picker, the block methods and the member rows.
// Reason: the text and target of a category row are plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";
import { siteCount, subText } from "../../../src/ui/js/suggest.js";
import { rowOf, targetOf } from "../../../src/ui/js/targetpicker.js";
import { groupOf, isListCategory } from "../../../src/ui/js/ways.js";
import { categorySub, memberOfTarget, memberRows } from "../../../src/ui/js/pages/blocking/group_rows.js";

const NEWS = { kind: "category", key: "list:news", name: "News", count: 55 };

test("a category of the site list says how many sites it has", () => {
  assert.equal(siteCount(1), "1 site");
  assert.equal(siteCount(55), "55 sites");
  assert.equal(subText(NEWS), "55 sites");
  assert.equal(categorySub(NEWS), "category · 55 sites");
});

test("a picked category row is a category target blocked the way a site is", () => {
  const row = rowOf(NEWS);
  assert.deepEqual([row.key, row.kind, row.target, row.name, row.sub, row.badge], ["category:list:news", "category", "list:news", "News", "55 sites", "category"]);
  const t = targetOf(row);
  assert.equal(t.kind, "category");
  assert.equal(t.target, "list:news");
  assert.equal(isListCategory(t), true);
  assert.equal(groupOf(t), "site");
  assert.equal(groupOf({ kind: "category", target: "distracting" }), "category");
});

test("the member search lists a category after the items, and ticking it makes a site-like member", () => {
  const found = { items: [], categories: [NEWS], site: null, sites: [{ host: "cnn.com", name: "CNN", hosts: ["cnn.com"] }], apps: [] };
  const rows = memberRows(new Map(), "news", found);
  assert.deepEqual(rows.map((r) => r.k), ["category", "site"]);
  const m = memberOfTarget({ kind: "category", name: "list:news", display: "News", count: 55 });
  assert.equal(m.kind, "site");
  assert.equal(m.type, "category");
  assert.equal(m.sub, "category · 55 sites");
  assert.deepEqual(m.targets, ["list:news"]);
  assert.equal(memberOfTarget({ kind: "category", name: "games", display: "Games" }).kind, "app");
});
