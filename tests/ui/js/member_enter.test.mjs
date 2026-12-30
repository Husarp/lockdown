// Node tests for js/pages/blocking/member_enter.js: the result of Enter in a group's member search.
// Reason: the choice and the order of the steps are plain logic, checked without a browser.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";

const me = await import("../../../src/ui/js/pages/blocking/member_enter.js");

const itemRow = { key: "c:i:7", k: "item", item: { id: 7, name: "Reddit" } };
const siteRow = { key: "c:n:site:spotify.com", k: "site", site: { host: "spotify.com", name: "Spotify", hosts: ["spotify.com", "scdn.co"] } };
const appRow = { key: "c:n:app:zzapp.exe", k: "app", app: { exe: "zzapp.exe", name: "Zzapp", path: "C:\\Zz\\zzapp.exe" } };
const memberRow = { key: "m:i:3", k: "member", m: { name: "YouTube" } };

test("the top match is the first item, site or app row, never a ticked member", () => {
  assert.equal(me.topMatch([itemRow, siteRow, appRow]), itemRow);
  assert.equal(me.topMatch([siteRow, appRow]), siteRow);
  assert.equal(me.topMatch([memberRow, appRow]), appRow);
  assert.equal(me.topMatch([memberRow]), null);
  assert.equal(me.topMatch([]), null);
});

test("a category row is a top match and becomes the category member a tick makes", () => {
  const catRow = { key: "c:n:category:news", k: "category", cat: { key: "news", name: "News", count: 55 } };
  assert.equal(me.topMatch([memberRow, catRow, siteRow]), catRow);
  assert.deepEqual(me.targetOfRow(catRow), { kind: "category", name: "news", display: "News", count: 55 });
});

test("a site or app row becomes the same target a tick makes", () => {
  assert.deepEqual(me.targetOfRow(siteRow), { kind: "site", name: "spotify.com", display: "Spotify", hosts: ["spotify.com", "scdn.co"] });
  assert.deepEqual(me.targetOfRow({ k: "site", site: { host: "example.org", hosts: ["example.org"] } }),
    { kind: "site", name: "example.org", display: "example.org", hosts: ["example.org"] });
  assert.deepEqual(me.targetOfRow(appRow), { kind: "app", name: "zzapp.exe", display: "Zzapp", path: "C:\\Zz\\zzapp.exe" });
  assert.equal(me.targetOfRow(itemRow), null);
});

test("a typed website address goes first, then the top row", () => {
  const site = { kind: "site", name: "example.org", display: "example.org" };
  assert.deepEqual(me.enterChoice(site, [itemRow]), { site });
  assert.deepEqual(me.enterChoice(null, [itemRow, appRow]), { row: itemRow });
  assert.equal(me.enterChoice(null, [memberRow]), null);
});

function env(over = {}) {
  const calls = [];
  return {
    calls,
    text: () => "zz", current: () => true, refresh: async () => calls.push("refresh"), site: () => null, rows: () => [appRow],
    addSite: (s) => (calls.push(["site", s.name]), true), addRow: (r) => (calls.push(["row", r.key]), true),
    clear: () => calls.push("clear"), ...over,
  };
}

test("Enter adds the top row and clears the box for the next one", async () => {
  const e = env();
  assert.equal(await me.onEnter(e), true);
  assert.deepEqual(e.calls, [["row", "c:n:app:zzapp.exe"], "clear"]);
});

test("results older than the typed text are searched first, then the new top row is added", async () => {
  let rows = [];
  const e = env({ current: () => false, rows: () => rows });
  e.refresh = async () => { e.calls.push("refresh"); rows = [siteRow]; };
  assert.equal(await me.onEnter(e), true);
  assert.deepEqual(e.calls, ["refresh", ["row", "c:n:site:spotify.com"], "clear"]);
});

test("a typed address is added through addSite", async () => {
  const e = env({ site: () => ({ kind: "site", name: "example.org", display: "example.org" }) });
  assert.equal(await me.onEnter(e), true);
  assert.deepEqual(e.calls, [["site", "example.org"], "clear"]);
});

test("a refused add keeps the text, and an empty box or no match does nothing", async () => {
  const refused = env({ addRow: (r) => (refused.calls.push(["row", r.key]), false) });
  assert.equal(await me.onEnter(refused), false);
  assert.deepEqual(refused.calls, [["row", "c:n:app:zzapp.exe"]]);
  const empty = env({ text: () => "" });
  assert.equal(await me.onEnter(empty), false);
  assert.deepEqual(empty.calls, []);
  const none = env({ rows: () => [memberRow] });
  assert.equal(await me.onEnter(none), false);
  assert.deepEqual(none.calls, []);
});
