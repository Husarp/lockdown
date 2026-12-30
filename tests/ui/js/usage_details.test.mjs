// The pure parts of js/usage_details.js (the chart-mark details dialog) and the click contract of js/charts.js: a
// timeline stretch as a query, a row's numbers and HTML, and the data-pick / tab stop each chart's marks get.
import test from "node:test";
import assert from "node:assert/strict";

const ud = await import("../../../src/ui/js/usage_details.js");
const ch = await import("../../../src/ui/js/charts.js");

test("a stretch of the strip is a from / to query on its day, past midnight too", () => {
  assert.deepEqual(ud.spanOf("2026-10-11", "570,25,distracting"), { from: "2026-10-11 09:30", to: "2026-10-11 09:55" });
  assert.deepEqual(ud.spanOf("2026-10-11", "1380,60,productive"), { from: "2026-10-11 23:00", to: "2026-10-12 00:00" });
  assert.deepEqual(ud.spanOf("2026-12-31", "0,1440,neutral"), { from: "2026-12-31 00:00", to: "2027-01-01 00:00" });
});

test("a row shows the sorted number first and escapes every value", () => {
  const r = { key: "site:<b>", kind: "site", name: "<b>", display: "<b>x</b>", cat_name: "Dist<", color: "red\"", time: "20 m", switches: 2 };
  assert.deepEqual(ud.numbers(r, "time"), ["20 m", "2 switches"]);
  assert.deepEqual(ud.numbers(r, "switches"), ["2 switches", "20 m"]);
  assert.deepEqual(ud.numbers({ ...r, switches: 0 }, "switches"), ["0 switches", "20 m"]);
  const html = ud.rowHtml(r);
  assert.ok(!html.includes("<b>x</b>") && html.includes("&lt;b&gt;x&lt;/b&gt;") && html.includes("Dist&lt;"));
  assert.match(html, /data-act="cat"/);
  assert.match(html, /data-act="open"/);
  assert.match(ud.rowHtml({ ...r, kind: "app", name: "code.exe", display: "Code" }), /<span>code\.exe<\/span>/);
});

const picks = (prims) => prims.filter((p) => p.a["data-pick"] !== undefined).map((p) => p.a["data-pick"]);

test("every chart names its marks with data-pick", () => {
  const bars = ch.layoutBars({ bars: [{ label: "Mon", value: 60 }, { label: "Tue", value: 30, today: true }] }, 300, 170, 1).prims;
  assert.deepEqual(picks(bars), ["0", "1"]);
  const trend = ch.layoutTrend({ points: [{ label: "1", value: 10, weekday: 0 }, { label: "2", value: 20, weekday: 1 }] }, 300, 180, 1).prims;
  assert.deepEqual(picks(trend), ["0", "1"]);
  const tl = ch.layoutTimeline({ segments: [{ start: 600, len: 30, kind: "distracting" }, { start: 630, len: 5, kind: "idle" }], startHour: 6 }, 600, 46, 1).prims;
  assert.deepEqual(picks(tl), ["600,30,distracting"]);                 // (no pick for idle)
  const heat = ch.layoutHeatmap({ rows: [{ label: "Mon", minutes: Array(24).fill(0) }] }, 600, 230, 1).prims;
  assert.equal(picks(heat).length, 24);
  assert.equal(picks(heat)[13], "0,13");
  const donut = ch.layoutDonut({ parts: [{ value: 5, color: "red", tip: "a" }, { value: 0, color: "blue", tip: "b" }, { value: 2, color: "green", tip: "c" }] }, 110, 110, 1).prims;
  assert.deepEqual(picks(donut), ["0", "2"]);                           // (an empty part can't be picked)
  const hours = ch.layoutHourBars({ counts: { 9: 4, 14: 1 } }, 600, 200, 1).prims;
  assert.ok(picks(hours).includes("9") && picks(hours).includes("14"));
});

test("pickable gives one tab stop, button roles and the tooltip as the name", () => {
  const prims = ch.layoutBars({ bars: [{ label: "Mon", value: 60, tip: "Monday 11 October  1 h\nEmergency unlock 14:00 to 14:20" }, { label: "Tue", value: 30 }] }, 300, 170, 1).prims;
  const state = { focus: null };
  ch.pickable(prims, state, "Bars");
  const marks = prims.filter((p) => p.a["data-pick"] !== undefined);
  assert.deepEqual(marks.map((p) => p.a.tabindex), ["0", "-1"]);
  assert.ok(marks.every((p) => p.a.role === "button" && p.a.class.includes("ch-pick")));
  assert.equal(marks[0].a["aria-label"], "Monday 11 October  1 h, Emergency unlock 14:00 to 14:20");
  assert.equal(marks[1].a["aria-label"], "Bars");
  state.focus = "1";
  const again = ch.layoutBars({ bars: [{ label: "Mon", value: 60 }, { label: "Tue", value: 30 }] }, 300, 170, 1).prims;
  ch.pickable(again, state, "Bars");
  assert.deepEqual(again.filter((p) => p.a["data-pick"] !== undefined).map((p) => p.a.tabindex), ["-1", "0"]);
});
