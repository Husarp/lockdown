// The top bar's mode menu (src/ui/js/mode_menu.js): the items it lists for each state of the modes.
import test from "node:test";
import assert from "node:assert/strict";

const { menuItems } = await import("../../../src/ui/js/mode_menu.js");
const { modeIcon, nowView } = await import("../../../src/ui/js/pages/modes.js");

const MODES = [{ id: "work", name: "Work" }, { id: "focus", name: "Focus" }, { id: "own1", name: "Reading" }];
const calls = [];
const act = { start: (m) => calls.push(["start", m.id]), stop: () => calls.push(["stop"]), create: () => calls.push(["create"]), manage: () => calls.push(["manage"]) };
const stopOf = (a) => nowView(a, 0).stop;
const rows = (items) => items.map((it) => (it.sep ? "---" : `${it.label}|${it.end || ""}|${it.disabled ? "off" : "on"}`));
const on = (over) => ({ id: "work", name: "Work", locked: false, by_schedule: false, ends_at: null, phase: null, ...over });

test("with no mode on, every mode has Start, then a line, New mode and Manage modes", () => {
  const items = menuItems({ modes: MODES, active: null }, modeIcon, stopOf, act);
  assert.deepEqual(rows(items), ["Work|Start|on", "Focus|Start|on", "Reading|Start|on", "---", "New mode||on", "Manage modes||on"]);
  assert.deepEqual(items.slice(0, 3).map((it) => it.icon), ["briefcase", "target", "layers"]);
  assert.deepEqual(items.slice(0, 3).map((it) => it.aria), ["Start Work", "Start Focus", "Start Reading"]);
  items[1].onClick(); items[4].onClick(); items[5].onClick();
  assert.deepEqual(calls.splice(0), [["start", "focus"], ["create"], ["manage"]]);
});

test("the mode that is on has Stop, and a locked one says until when", () => {
  let items = menuItems({ modes: MODES, active: on() }, modeIcon, stopOf, act);
  assert.deepEqual(rows(items).slice(0, 2), ["Work|Stop|on", "Focus|Start|on"]);
  assert.equal(items[0].aria, "Stop Work");
  items[0].onClick();
  assert.deepEqual(calls.splice(0), [["stop"]]);
  items = menuItems({ modes: MODES, active: on({ locked: true, ends_at: "2026-10-11T16:42:00" }) }, modeIcon, stopOf, act);
  assert.equal(items[0].end, "Stop (locked until 16:42)");
  assert.equal(items[0].aria, "Stop Work (locked until 16:42)");
});

test("a mode on by its schedule has no Stop here, the Modes page's rule", () => {
  const items = menuItems({ modes: MODES, active: on({ id: "focus", name: "Focus", by_schedule: true, ends_at: "2026-10-11T23:59:00" }) }, modeIcon, stopOf, act);
  assert.equal(rows(items)[1], "Focus|On by its schedule|off");
  assert.equal(items[1].onClick, undefined);
  assert.equal(items[1].aria, "Focus is on by its schedule");
});

test("with no modes at all: only New mode and Manage modes, and no line above them", () => {
  assert.deepEqual(rows(menuItems({ modes: [], active: null }, modeIcon, stopOf, act)), ["New mode||on", "Manage modes||on"]);
});
