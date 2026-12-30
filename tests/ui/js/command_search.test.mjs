// Node tests of the Ctrl+K search's entries and ranking (src/ui/js/search_index.js) and of the shortcut keys
// (src/ui/js/shortcuts.js): the pure parts, with the pages' own sources read as text.
// Reason: the entries repeat the pages' tabs and cards, and a renamed tab or card must fail here.
// Defines: test cases only.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const si = await import("../../../src/ui/js/search_index.js");
const ks = await import("../../../src/ui/js/shortcuts.js");
const { NAV } = await import("../../../src/ui/js/router.js");

const source = (path) => readFileSync(new URL(`../../../src/ui/js/${path}`, import.meta.url), "utf8");
const PAGE_FILES = { settings: ["pages/settings.js", "pages/settings_cats.js", "pages/settings_accent.js", "applog.js"], antibypass: ["pages/antibypass.js"], notifications: ["pages/notifications.js"],
  reminders: ["pages/reminders.js"], blocking: ["pages/blocking/protection.js"], about: ["pages/about.js"] };
const all = () => [...si.actionEntries({}), ...si.pageEntries(), ...si.cardEntries()];

test("the tabs are the pages' own tabs, in their order", () => {
  for (const page of ["blocking", "screentime"]) {
    const m = /export const TABS = (\[.*?\]);/.exec(source(`pages/${page}.js`));
    assert.deepEqual(si.TABS[page], JSON.parse(m[1]), page);
  }
  assert.deepEqual(si.TABS.notifications.map((t) => t[0]), JSON.parse(/const TABS = (\[.*?\]);/.exec(source("pages/notifications.js"))[1]));
});

test("every card is found in its page by its data-card or its heading", () => {
  for (const c of si.CARDS) {
    const text = PAGE_FILES[c.page].map(source).join("\n");
    if (c.card) assert.ok(text.includes(`data-card="${c.card}"`), `${c.page}: data-card="${c.card}"`);
    if (c.heading) assert.ok(text.includes(`<h3>${c.heading}</h3>`), `${c.page}: <h3>${c.heading}</h3>`);
    if (!c.card && !c.heading) assert.ok(c.fields && text.includes(`<b>${c.fields[0]}</b>`), `${c.page}: field ${c.fields?.[0]}`);
  }
});

test("every sidebar page is an entry and the first 9 carry Ctrl and their number", () => {
  const pages = si.pageEntries().filter((e) => !e.key.includes("/"));
  assert.deepEqual(pages.map((e) => e.title), NAV.filter(Boolean).map((n) => n.title));
  assert.deepEqual(pages.map((e) => e.keys), [...Array.from({ length: 9 }, (_, i) => `Control+${i + 1}`), "", ""]);
  assert.deepEqual(si.pageEntries().find((e) => e.key === "page:blocking/protect").run, { go: ["blocking", { tab: "protect" }] });
});

test("a field entry jumps to its row inside its card", () => {
  const e = si.cardEntries().find((x) => x.title === "Reduce motion");
  assert.equal(e.sub, "Settings · Appearance");
  assert.deepEqual(e.run, { jump: { page: "settings", tab: undefined, card: "look", heading: undefined, field: "Reduce motion" } });
  const about = si.cardEntries().find((x) => x.title === "Updates" && x.sub === "About");
  assert.equal(about.run.jump.field, "Updates");                         // (that card has no key or heading)
});

test("no query shows the actions and the sidebar pages only", () => {
  const shown = si.rank(all(), "  ");
  assert.ok(shown.length > 0 && shown.every((e) => e.kind === "action" || (e.kind === "page" && !e.key.includes("/"))));
  assert.equal(shown[0].title, "Add a block");
});

test("small typos are fine, a title match comes before a match in the other words", () => {
  assert.equal(si.rank(all(), "netwrk log")[0].title, "Network Log");
  const safe = si.rank(all(), "safe search").map((e) => e.title);
  assert.equal(safe[0], "Safe search");
  assert.ok(safe.indexOf("Site protection") > safe.indexOf("Safe search"));          // (found through its words only)
  assert.deepEqual(si.rank(all(), "zzqqxx"), []);
});

test("a title that starts with the query comes first, then the kind order", () => {
  const entries = si.dataEntries({ items: [{ id: 1, name: "My Focus app", type: "app", sub: "focus.exe", icon: { k: "app", n: "focus.exe" } }],
    modes: [{ id: "focus", name: "Focus" }] });
  assert.deepEqual(si.rank(entries, "focus").map((e) => e.title), ["Focus", "My Focus app"]);
  assert.equal(si.rank(all(), "e", 7).length, 7);
});

test("the actions follow the status", () => {
  const titles = (st) => si.actionEntries(st).map((e) => e.title);
  assert.ok(titles({}).includes("Pause blocks") && !titles({}).includes("Resume blocks"));
  assert.ok(titles({ pause: { until: "2026-10-11T16:00:00" } }).includes("Resume blocks"));
  const off = titles({ off: "2026-10-11T15:00:00", pause: { until: "x" } });
  assert.ok(off.includes("Turn Lockdown back on") && !off.includes("Resume blocks") && !off.some((t) => t.startsWith("Pause blocks")));
  assert.ok(titles({ pause_text: "Pause blocks for 10 min" }).includes("Pause blocks for 10 min"));       // (the saved length)
  assert.ok(titles({ mode: { name: "Focus" } }).includes("Stop Focus"));
  assert.ok(titles({ antibypass: { status: "phrase" } }).includes("Unlock to edit"));
  assert.ok(titles({ antibypass: { status: "free", unlocked_until: "2026-10-11T16:00:00" } }).includes("Lock now"));
  assert.deepEqual(si.actionEntries({}).find((e) => e.title === "Resume blocks"), undefined);
  assert.deepEqual(si.actionEntries({ pause: {} }).find((e) => e.title === "Resume blocks").run, { call: "pause_resume" });
});

test("items, groups and modes from Python become entries", () => {
  const [item, group, solo, mode] = si.dataEntries({
    items: [{ id: 5, name: "Reddit", type: "site", sub: "reddit.com · old.reddit.com", icon: { k: "site", n: "reddit.com" }, disabled: true }],
    groups: [{ id: 2, name: "Fun", count: 3, disabled: false, look: { icon: "game", color: "teal" } }, { id: 3, name: "Solo", count: 1, disabled: true }],
    modes: [{ id: "work", name: "Work" }],
  });
  assert.equal(item.sub, "reddit.com · old.reddit.com · Disabled");
  assert.deepEqual([item.run, item.app], [{ item: 5 }, { k: "site", n: "reddit.com" }]);
  assert.equal(group.sub, "3 members");
  assert.equal(solo.sub, "1 member · Disabled");
  assert.deepEqual(mode.run, { mode: "work" });
  assert.deepEqual([group.look, solo.look, mode.tile, item.tile], [{ icon: "game", color: "teal" }, null, "k-mode", ""]);
  const [cat] = si.dataEntries({ items: [{ id: 9, name: "Games", type: "category", sub: "Category", icon: { k: "category", n: "games" } }] });
  assert.deepEqual([cat.app, cat.tile, cat.icon], [null, "k-brand", "layers"]);       // (a category has no app or site icon)
});

test("every action has the tile of its kind", () => {
  const tiles = Object.fromEntries(si.actionEntries({ mode: { name: "Work" }, antibypass: { status: "phrase" } }).map((e) => [e.key, e.tile]));
  assert.equal(tiles["action:add"], "k-brand");
  assert.equal(tiles["action:pause"], "k-temp");
  assert.equal(tiles["action:stop-mode"], "k-mode");
  assert.equal(tiles["action:unlock"], "k-protect");
  assert.equal(tiles["action:emergency"], "k-emerg");
  assert.ok(Object.values(tiles).every(Boolean));
});

test("Ctrl with K, N, F or a digit is a shortcut, by key or by key position", () => {
  const of = (e, inText) => ks.shortcutOf({ key: "", code: "", ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...e }, inText);
  assert.deepEqual(of({ key: "k", ctrlKey: true }), { id: "search" });
  assert.deepEqual(of({ key: "N", ctrlKey: true }), { id: "add" });
  assert.deepEqual(of({ key: "f", ctrlKey: true }), { id: "find" });
  assert.deepEqual(of({ key: "л", code: "KeyK", ctrlKey: true }), { id: "search" });           // (a Cyrillic layout)
  assert.deepEqual(of({ key: "&", code: "Digit1", ctrlKey: true }), { id: "page", n: 1 });     // (AZERTY)
  assert.deepEqual(of({ key: "9", code: "Numpad9", ctrlKey: true }), { id: "page", n: 9 });
  assert.equal(of({ key: "0", code: "Digit0", ctrlKey: true }), null);
  assert.equal(of({ key: "k", ctrlKey: true, altKey: true }), null);                          // (AltGr)
  assert.equal(of({ key: "K", ctrlKey: true, shiftKey: true }), null);
  assert.equal(of({ key: "k" }), null);
});

test("? opens the list outside a text box only", () => {
  assert.deepEqual(ks.shortcutOf({ key: "?", shiftKey: true }, false), { id: "help" });
  assert.equal(ks.shortcutOf({ key: "?", shiftKey: true }, true), null);
});

test("key names read the way the keyboard says them", () => {
  assert.equal(ks.keyText("Control+K"), "Ctrl + K");
  assert.equal(ks.keyText("Control+A Meta+A"), "Ctrl + A or Win + A");
  assert.equal(ks.keyText("Escape"), "Esc");
  assert.equal(ks.keyHtml("Control+<"), "<kbd>Ctrl</kbd> + <kbd>&lt;</kbd>");
});

test("the list of shortcuts names every sidebar page it opens and the plan's shortcuts", () => {
  const rows = ks.globalShortcuts();
  const keys = rows.map((r) => r[0]);
  for (const k of ["Control+K", "Control+N", "Control+F", "Escape", "?"]) assert.ok(keys.includes(k), k);
  assert.deepEqual(rows.filter((r) => /^Control\+\d$/.test(r[0])).map((r) => r[1]), NAV.filter(Boolean).slice(0, 9).map((n) => `Open ${n.title}`));
});

test("UI words follow the copy rules: no leading Who/What/Where/When/Why, no dashes as punctuation, US spelling", () => {
  const words = [...all().map((e) => [e.title, e.sub]), ...ks.globalShortcuts(), ...ks.TEXT_SHORTCUTS].flat().filter(Boolean);
  for (const w of words) {
    assert.ok(!/^(who|what|where|when|why)\b/i.test(w), w);
    assert.ok(!/[\u2013\u2014]| - /.test(w), w);
    assert.ok(!/colour|behaviour|grey|minimis|recognis/i.test(w), w);
  }
});
