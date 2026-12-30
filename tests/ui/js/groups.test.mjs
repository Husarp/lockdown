import test from "node:test";
import assert from "node:assert/strict";

// the modules only touch the DOM in mount() / the dialogs, so their pure helpers import fine in node.
const g = await import("../../../src/ui/js/pages/blocking/group_rows.js");
const cm = await import("../../../src/ui/js/customize_member.js");
const ways = await import("../../../src/ui/js/ways.js");
const gi = await import("../../../src/ui/js/groupicons.js");
const { readFileSync } = await import("node:fs");

const item = (id, name, over = {}) => ({ id, name, kind: "site", type: "site", icon: { k: "site", n: `${name.toLowerCase()}.com` }, sub: `site · ${name.toLowerCase()}.com`,
  targets: [`${name.toLowerCase()}.com`], hosted: false, item_way: "dns", ...over });
const tick = (it, over = {}) => ({ ...g.memberOfItem(it), ...over });

test("a card's grey line: N members, the first names, and how many more", () => {
  assert.equal(g.membersLine({ count: 0, names: [] }), "no members");
  assert.equal(g.membersLine({ count: 1, names: ["Reddit"] }), "1 member · Reddit");
  assert.equal(g.membersLine({ count: 3, names: ["Game", "Reddit", "YouTube"] }), "3 members · Game, Reddit, YouTube");
  assert.equal(g.membersLine({ count: 11, names: ["a", "b", "c"] }), "11 members · a, b, c and 8 more");
});

test("the way button and the extras button say what the member has", () => {
  assert.equal(g.wayLabel({ kind: "app", way: null }), "Group's way");
  assert.equal(g.wayLabel({ kind: "app", way: "minimize" }), "Its own way: Minimize");
  assert.equal(g.wayLabel({ kind: "app", way: "close,background,internet" }), "Its own way: Close app + its background processes + Block internet");
  assert.equal(g.wayLabel({ kind: "site", way: "dns,close" }), "Its own way: Can't load + Close the tab");
  assert.equal(g.extrasLabel({ overrides: {} }), "Extra limits");
  assert.equal(g.extrasLabel({ overrides: { time_limit: {}, temporary: {} } }), "Extra limits · 2");
});

test("wayText names the flags in a steady order", () => {
  assert.equal(ways.wayText("app", "internet,close"), "Close app + Block internet");
  assert.equal(ways.wayText("site", "back"), "Go back");
  assert.equal(ways.wayText("app", null), "");
});

test("program files are told apart by their extension (display only - Python checks again)", () => {
  for (const exe of ["game.jar", "run.bat", "tool.PY", "x.ps1", "a.vbs"]) assert.equal(g.isHosted(exe), true, exe);
  for (const exe of ["game.exe", "chrome.exe", "", null]) assert.equal(g.isHosted(exe), false, String(exe));
});

test("untyped, the Members box shows only the ticked members by name; typed, what the search found", () => {
  const members = new Map([[ "i:2", tick(item(2, "Reddit")) ], [ "i:1", tick(item(1, "Game", { kind: "app", type: "app" })) ]]);
  assert.deepEqual(g.memberRows(members, "", null).map((r) => r.m.name), ["Game", "Reddit"]);
  assert.deepEqual(g.memberRows(members, "tube", null), []);
  const found = { items: [item(3, "YouTube")], apps: [{ name: "Spotify", exe: "spotify.exe", path: "C:\\s.exe", steam: false }], site: { host: "tube.com" } };
  const rows = g.memberRows(members, "tube", found);
  assert.deepEqual(rows.map((r) => r.k), ["item", "site", "app"]);
  assert.equal(new Set(rows.map((r) => r.key)).size, 3);                        // (stable, distinct keys for the virtual list)
  assert.ok(!rows.some((r) => r.key.startsWith("m:")));
});

test("the listed sites of the search follow the typed address and come before the apps; a pick keeps all its host names", () => {
  const yt = { name: "YouTube", host: "youtube.com", hosts: ["youtube.com", "googlevideo.com"], category: "Video & streaming" };
  const found = { items: [], apps: [{ name: "Spotify", exe: "spotify.exe", path: "C:\\s.exe", steam: false }], site: { host: "tube.example" }, sites: [yt] };
  const rows = g.memberRows(new Map(), "tube", found);
  assert.deepEqual(rows.map((r) => [r.k, r.key]), [["site", "c:n:site:tube.example"], ["site", "c:n:site:youtube.com"], ["app", "c:n:app:spotify.exe"]]);
  assert.equal(g.siteSub(yt), "youtube.com · Video & streaming");
  assert.equal(g.siteSub({ host: "x.org" }), "x.org");
  assert.deepEqual(g.memberRows(new Map(), "tube", { items: [], apps: [], site: null, loading: false }), []);          // (an older answer without `sites`)
  const m = g.memberOfTarget({ kind: "site", name: yt.host, display: yt.name, hosts: yt.hosts });
  assert.deepEqual(m.targets, ["youtube.com", "googlevideo.com"]);
  assert.equal(g.duplicateOf(new Map([[m.key, m]]), ["googlevideo.com"]), m);                              // (typing another of its hosts is the same member)
  assert.deepEqual(m.target, { kind: "site", name: "youtube.com", display: "YouTube", path: null });
});

test("Enter in the search box adds the typed address: a listed site with its friendly name and hosts, else the address itself", () => {
  const tt = { name: "TikTok", host: "tiktok.com", hosts: ["tiktok.com", "tiktokcdn.com"], category: "Social" };
  assert.deepEqual(g.enterSiteOf({ items: [], apps: [], site: null, sites: [tt] }, " https://www.TikTok.com/x "), { kind: "site", name: "tiktok.com", display: "TikTok", hosts: tt.hosts });
  assert.deepEqual(g.enterSiteOf({ items: [], apps: [], site: { host: "example.org" }, sites: [] }, "example.org"), { kind: "site", name: "example.org", display: "example.org" });
  assert.equal(g.enterSiteOf({ items: [], apps: [], site: null, sites: [tt] }, "tik"), null);              // (words, not an address)
  assert.equal(g.enterSiteOf({ items: [], apps: [], site: null, sites: [tt] }, "reddit.com"), null);        // (the first suggestion is some other site)
  assert.equal(g.enterSiteOf(null, "tiktok.com"), null);
});

test("a member for something new keeps what Python needs to make it", () => {
  const m = g.memberOfTarget({ kind: "app", name: "spotify.exe", display: "Spotify", path: "C:\\Spotify\\spotify.exe" });
  assert.equal(m.id, null);
  assert.deepEqual(m.target, { kind: "app", name: "spotify.exe", display: "Spotify", path: "C:\\Spotify\\spotify.exe" });
  assert.equal(m.key, "n:app:spotify.exe");
  assert.equal(g.memberOfTarget({ kind: "app", name: "game.jar" }).hosted, true);
  const site = g.memberOfTarget({ kind: "site", name: "twitch.tv" });
  assert.deepEqual([site.name, site.kind, site.hosted, site.target.path], ["twitch.tv", "site", false, null]);
});

test("a whole category is a new member that is blocked like an app and sent to Python as a category", () => {
  const m = g.memberOfTarget({ kind: "category", name: "games", display: "Games" });
  assert.deepEqual([m.id, m.key, m.name, m.kind, m.type, m.hosted], [null, "n:category:games", "Games", "app", "category", false]);
  assert.deepEqual(m.icon, { k: "category", n: "games" });
  assert.deepEqual(m.targets, ["games"]);
  const p = g.donePayload(new Map([[m.key, m]]));
  assert.deepEqual(p.pending, [{ kind: "category", name: "games", display: "Games", path: null, overrides: {}, way: null }]);
  const listed = tick(item(4, "Games", { kind: "app", type: "category", targets: ["games"] }));
  assert.equal(g.duplicateOf(new Map([["i:4", listed]]), m.targets).name, "Games");     // (one that is a member already is refused)
});

test("the same thing twice is found by any of its names", () => {
  const members = new Map([["i:2", tick(item(2, "YouTube", { targets: ["youtube.com", "googlevideo.com"] }))]]);
  assert.equal(g.duplicateOf(members, "YouTube.com").name, "YouTube");
  assert.equal(g.duplicateOf(members, ["x.com", "googlevideo.com"]).name, "YouTube");
  assert.equal(g.duplicateOf(members, "reddit.com"), null);
});

test("Done sends forms for the extra rules, ids for what is listed and targets for what is new", () => {
  const members = new Map();
  members.set("i:2", tick(item(2, "Reddit"), { way: "close", overrides: { time_limit: { rule_type: "time_limit", daily_limit_min: 90 } } }));
  members.set("n:site:twitch.tv", g.memberOfTarget({ kind: "site", name: "twitch.tv", display: "Twitch" }));
  const p = g.donePayload(members);
  assert.equal(p.members.length, 1);
  assert.equal(p.members[0].id, 2);
  assert.equal(p.members[0].way, "close");
  const form = p.members[0].overrides.time_limit;
  assert.equal(form.rule_type, "time_limit");
  assert.equal(form.day, "1h30");                                              // the form the editor shows, not a rule dict
  assert.equal("daily_limit_min" in form, false);
  assert.deepEqual(p.pending, [{ kind: "site", name: "twitch.tv", display: "Twitch", path: null, overrides: {}, way: null }]);
  assert.equal(JSON.stringify(p).includes("confirmed"), false);
});

test("the group's own way boxes: closing excludes minimizing, and an app way of 'background' only is none", () => {
  // createWays builds DOM; the pure part is checked in the browser test. Here: the module exports what the page uses.
  assert.equal(typeof ways.createWays, "function");
  assert.equal(cm.createWays, undefined);                                       // (one implementation: js/ways.js)
  assert.deepEqual(ways.APP_WAYS.map((w) => w[0]), ["close", "background", "minimize", "grey", "internet"]);
  assert.deepEqual(ways.SITE_WAYS.map((w) => w[0]), ["dns", "close", "back", "minimize"]);
});

// ---------------------------------------------------------------- a group's icon and colour (js/groupicons.js)

test("the picker's icons: sections of unique keys with a label each, the phone's 24 among them", () => {
  assert.equal(new Set(gi.KEYS).size, gi.KEYS.length);
  assert.ok(gi.KEYS.length >= 55 && gi.KEYS.length <= 70);
  for (const key of ["moon", "phone", "game", "social", "video", "chat", "music", "news", "web", "photo", "shopping", "money", "casino", "food", "sport",
    "work", "school", "book", "focus", "coffee", "heart", "star", "bolt", "folder"]) assert.ok(gi.KEYS.includes(key), key);
  for (const [title, list] of gi.SECTIONS) {
    assert.ok(title && list.length, title);
    for (const [key, sprite, label] of list) assert.ok(key && sprite && label, key);
  }
  assert.deepEqual(gi.HUES.map(([c]) => c), ["red", "orange", "amber", "green", "teal", "blue", "indigo", "violet", "pink", "slate"]);
});

test("every icon key has its own symbol in the sprite once the module is loaded (and an unknown key is a folder)", async () => {
  const icons = await import("../../../src/ui/js/icons.js");
  for (const [key, sprite] of gi.SECTIONS.flatMap(([, list]) => list)) assert.ok(icons.PATHS[sprite], `${key}: no symbol ${sprite}`);
  assert.equal(gi.symbolOf("car"), "car");
  assert.equal(gi.symbolOf("rocketship"), "folder");
  assert.equal(gi.symbolOf(null), "folder");
  assert.equal(gi.hueOf("blue"), "blue");
  assert.equal(gi.hueOf("BLUE"), "orange");
  assert.equal(gi.hueOf(undefined), "orange");
});

test("the automatic icon follows the phone's word table: whole words for short stems", () => {
  assert.equal(gi.autoIcon("Good Night"), "moon");
  assert.equal(gi.autoIcon("Nocna zmiana"), "moon");
  assert.equal(gi.autoIcon("Instagram"), "social");                             // not a game ("gra" only as a whole word)
  assert.equal(gi.autoIcon("Better"), "folder");                                // not a casino
  assert.equal(gi.autoIcon("Betting"), "casino");
  assert.equal(gi.autoIcon("Senior"), "folder");
  assert.equal(gi.autoIcon("Ready"), "folder");
  assert.equal(gi.autoIcon("read"), "book");
  assert.equal(gi.autoIcon("Szkoła"), "school");
  assert.equal(gi.autoIcon(""), "folder");
  assert.equal(gi.autoIcon(null), "folder");
});

test("the page's icon keys, hues and word table are the ones Python checks (src/group_look.py)", () => {
  const py = readFileSync(new URL("../../../src/group_look.py", import.meta.url), "utf8");
  const keys = [...py.slice(py.indexOf("KEYS = ("), py.indexOf("DEFAULT_KEY")).matchAll(/"([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(gi.KEYS, keys);
  const hues = [...py.slice(py.indexOf("HUES = ("), py.indexOf("# The automatic")).matchAll(/"([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(gi.HUES.map(([c]) => c), hues);
});

test("a group's chip names its icon symbol and its dot the hue; a repaint changes only those", () => {
  const html = gi.chipHtml({ icon: "car", color: "blue" }, "gp-ic");
  assert.match(html, /class="kic gp-ic"/);
  assert.match(html, /href="#i-car"/);
  assert.doesNotMatch(html, /hue-/);                                               // (the chip is neutral: the color is the dot's)
  assert.match(gi.dotHtml({ color: "blue" }), /class="dot hue-blue"/);
  assert.match(gi.dotHtml({ color: "nope" }), /hue-orange/);                       // (an invalid color gives the first automatic one)
  assert.match(gi.chipHtml({ icon: "bolt", color: "red" }), /href="#i-zap"/);
  const classes = new Set(["dot", "hue-blue"]);
  const use = { href: "#i-car", getAttribute: () => use.href, setAttribute: (_n, v) => { use.href = v; } };
  const node = { classList: { contains: (c) => classes.has(c), add: (c) => classes.add(c), remove: (c) => classes.delete(c), [Symbol.iterator]: () => classes[Symbol.iterator]() }, querySelector: () => use };
  gi.paint(node, { icon: "moon", color: "pink" });
  assert.deepEqual([...classes].sort(), ["dot", "hue-blue"]);                      // (paint changes the icon only)
  assert.equal(use.href, "#i-moon");
  gi.setHue(node, "pink");
  assert.deepEqual([...classes].sort(), ["dot", "hue-pink"]);
  gi.setHue(node, null);
  assert.deepEqual([...classes], ["dot"]);
});

const card = await import("../../../src/ui/js/pages/blocking/group_card.js");

test("a group card's state line: its dot by state, and the end while its own rules block", () => {
  assert.equal(g.stateDot("blocked"), "k-block");
  assert.equal(g.stateDot("pending"), "k-block");
  assert.equal(g.stateDot("allowed"), "k-ok");
  assert.equal(g.stateDot("unsaved"), "k-limit");
  assert.equal(g.stateDot("disabled"), "");
  assert.equal(g.stateText({ text: "5 of 5 blocked now", until_text: "until Mon 00:00" }), "5 of 5 blocked now · until Mon 00:00");
  assert.equal(g.stateText({ text: "Allowed now" }), "Allowed now");
});

test("a card's rule lines start with their kind's tile: the strip with its hours, meters, or one line", () => {
  const now = new Date(Date.UTC(2026, 9, 11, 15, 42));          // a page time: Sunday 15:42 in its UTC fields
  const sched = card.ruleHtml({ kind: "sched", title: "Blocked: Mon to Fri · all day", week: [[[0, 1440]], [], [], [], [], [], [[840, 1439]]],
    notes: ["+10 min during blocked hours"] }, now);
  assert.match(sched, /class="kic k-sched"/);
  assert.match(sched, /class="ws"/);
  assert.match(sched, /class="ws-ax"/);                                     // the hour scale under the tracks
  assert.match(sched, /class="ws-d now">S</);                              // Sunday is today
  assert.match(sched, /class="ws-now" style="left:65.42%"/);               // 15:42 of the day
  assert.match(sched, /<span class="gp-note">\+10 min during blocked hours<\/span>/);
  const limit = card.ruleHtml({ kind: "limit", title: "Limit", meters: [{ text: "12 min of 30 min today", frac: 0.4, tone: "ok" },
    { text: "5 min of 5 min this week", frac: 1, tone: "bad" }] });
  assert.match(limit, /class="kic k-limit"/);
  assert.match(limit, /<span class="gp-mt">12 min of 30 min today<\/span><span class="meter k-ok"><i style="width:40%"><\/i><\/span>/);
  assert.match(limit, /<span class="meter k-block"><i style="width:100%">/);
  assert.match(card.ruleHtml({ kind: "block", text: "Permanent", title: "x" }), /class="kic k-block".*<span class="gp-rt">Permanent<\/span>/);
  assert.match(card.ruleHtml({ kind: "nonsense", text: "<b>" }), /class="kic k-block".*&lt;b&gt;/);    // an unknown kind: the block tile, the text escaped
  const ways = card.waysHtml([{ kind: "app", text: "Apps: closed, internet cut" }, { kind: "site", text: "Sites: can't load" }]);
  assert.equal(ways.match(/class="gp-way"/g).length, 2);
  assert.match(ways, /#i-app".*Apps: closed, internet cut.*#i-globe".*Sites: can&#39;t load|#i-app".*Apps: closed, internet cut.*#i-globe".*Sites: can't load/);
});
