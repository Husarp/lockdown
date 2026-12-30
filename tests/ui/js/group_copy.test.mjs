// Node tests for js/pages/blocking/group_copy.js: the name and the starting values of a duplicated group.
import test from "node:test";
import assert from "node:assert/strict";

const gc = await import("../../../src/ui/js/pages/blocking/group_copy.js");

const fresh = { id: null, new: true, name: "", disabled: false, icon: "folder", color: "orange", icon_picked: false, color_picked: false,
  auto_color: "orange", rules: [], ways: { app: "close", site: "dns" }, members: [], now: "2026-10-11T15:42:17" };
const limit = { rule_type: "time_limit", daily_limit_min: 90 };
const running = { rule_type: "temporary", temp_until: "2026-10-11 17:42:17" };
const reddit = { id: 2, name: "Reddit", kind: "site", type: "site", icon: { k: "site", n: "reddit.com" }, sub: "site · reddit.com", targets: ["reddit.com"],
  hosted: false, item_way: "dns", way: "close", overrides: { time_limit: { rule_type: "time_limit", daily_limit_min: 30 }, temporary: running } };
const src = { id: 7, new: false, name: "Fun", disabled: true, icon: "game", icon_picked: false, color: "teal", color_picked: false, auto_color: "teal",
  rules: [limit, running], ways: { app: "close,background", site: null }, members: [reddit], extra_today: "+10 min today", now: "2026-10-11T15:42:17" };

test("a copy is named ' copy', then ' copy 2', ' copy 3' past the taken names in any case, cut to 100 letters", () => {
  assert.equal(gc.copyName("Fun", []), "Fun copy");
  assert.equal(gc.copyName("Fun", ["Fun", "Fun copy"]), "Fun copy 2");
  assert.equal(gc.copyName("Fun", new Set(["fun COPY", "Fun  copy 2"])), "Fun copy 3");
  assert.equal(gc.copyName("Fun copy", ["Fun copy"]), "Fun copy copy");
  assert.equal(gc.copyName("a".repeat(100), []), `${"a".repeat(95)} copy`);
  assert.equal(gc.copyName("a".repeat(100), [`${"a".repeat(95)} copy`]), `${"a".repeat(93)} copy 2`);
  assert.equal(gc.copyName(`${"b".repeat(94)} xyz`, []), `${"b".repeat(94)} copy`);          // (no space before " copy")
  assert.equal([...gc.copyName("😀".repeat(100), [])].length, 100);                          // (letters, as Python counts them)
});

test("Duplicate copies the rules, ways, look and members with their own ways and limits, minus a started temporary block", () => {
  const { g, dropped } = gc.copyOfGroup(src, fresh, ["Fun"], true);
  assert.deepEqual([g.id, g.new, g.name, g.disabled, g.extra_today, g.now], [null, true, "Fun copy", false, undefined, fresh.now]);
  assert.deepEqual(g.rules, [limit]);
  assert.deepEqual(g.ways, src.ways);
  assert.notEqual(g.ways, src.ways);
  assert.deepEqual([g.icon, g.icon_picked, g.color, g.color_picked, g.auto_color], ["game", false, "teal", true, "orange"]);
  assert.deepEqual(g.members.map((m) => [m.id, m.way, Object.keys(m.overrides)]), [[2, "close", ["time_limit"]]]);
  assert.equal(dropped, true);
  assert.deepEqual(Object.keys(src.members[0].overrides), ["time_limit", "temporary"]);         // (the source group is unchanged)
  assert.deepEqual(src.rules, [limit, running]);
});

test("Duplicate rules only copies no members, and dropped is false with nothing left out", () => {
  const { g, dropped } = gc.copyOfGroup({ ...src, rules: [limit] }, fresh, ["Fun", "Fun copy"], false);
  assert.deepEqual([g.name, g.members, g.rules, dropped], ["Fun copy 2", [], [limit], false]);
});

test("a picked icon and hue stay picked", () => {
  const { g } = gc.copyOfGroup({ ...src, icon: "plane", icon_picked: true, color: "violet", color_picked: true }, fresh, [], false);
  assert.deepEqual([g.icon, g.icon_picked, g.color, g.color_picked], ["plane", true, "violet", true]);
});

test("copiedRules leaves out a started temporary block and says so", () => {
  assert.deepEqual(gc.copiedRules(src), { rules: [limit], dropped: true });
  assert.deepEqual(gc.copiedRules({ ...src, rules: [limit] }), { rules: [limit], dropped: false });
  assert.deepEqual(src.rules, [limit, running]);                                               // (the source group is unchanged)
});
