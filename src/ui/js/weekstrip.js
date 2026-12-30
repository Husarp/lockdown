// The 7-day strip: one thin track per day, Monday first, with the blocked hours filled in, for a group card on
// Blocking > Groups and a rule line on Blocking > Overview. Python sends the minutes (schedule_week.py).
// Exports: weekStripHtml, todayIndex, STRIP_STYLE (the CSS, added once by a page that shows strips).
import { esc } from "./ui.js";

const LETTERS = ["M", "T", "W", "T", "F", "S", "S"];
const DAY = 1440;
const AXIS = ["00", "06", "12", "18", "24"];

/** Monday = 0 for a page time. A page time is a Date made from the trusted clock (challenge.js parseNaive): its UTC
 *  fields are the wall clock. */
export const todayIndex = (d) => (d.getUTCDay() + 6) % 7;

const pct = (min) => `${Math.round((Math.min(Math.max(min, 0), DAY) / DAY) * 10000) / 100}%`;

/** The strip as HTML. `days`: 7 lists of [start, end] minutes. `now`: a page time for the marker on today's track
 *  (null: no marker). `title`: the rule in words for the tooltip and the accessible name. `axis`: a row of hours (00,
 *  06, 12, 18, 24) under the tracks. */
export function weekStripHtml(days, { now = null, title = "", axis = false } = {}) {
  const today = now ? todayIndex(now) : -1, nowMin = now ? now.getUTCHours() * 60 + now.getUTCMinutes() : 0;
  const rows = LETTERS.map((letter, i) => {
    const spans = (days[i] || []).map(([a, b]) => `<i style="left:${pct(a)};width:${pct(b - a)}"></i>`).join("");
    const mark = i === today ? `<b class="ws-now" style="left:${pct(nowMin)}"></b>` : "";
    return `<span class="ws-d${i === today ? " now" : ""}">${letter}</span><span class="ws-t">${spans}${mark}</span>`;
  }).join("");
  const hours = axis ? `<span></span><span class="ws-ax">${AXIS.map((h, i) => `<b style="left:${i * 25}%">${h}</b>`).join("")}</span>` : "";
  return `<span class="ws" role="img" aria-label="${esc(title)}" title="${esc(title)}">${rows}${hours}</span>`;
}

export const STRIP_STYLE = `
.ws { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: calc(3px * var(--s)) var(--sp-2); width: 100%; }
.ws-d { color: var(--text-3); font-size: calc(9px * var(--s)); line-height: 1; font-weight: var(--fw-semibold); text-align: center; }
.ws-d.now { color: var(--text); }
.ws-t { position: relative; height: calc(5px * var(--s)); border-radius: var(--r-pill); background: var(--surface-3); }
.ws-t i { position: absolute; top: 0; bottom: 0; min-width: 2px; border-radius: var(--r-pill); background: var(--k-sched); }
.ws-now { position: absolute; top: calc(-3px * var(--s)); bottom: calc(-3px * var(--s)); width: 2px; margin-left: -1px; border-radius: 1px; background: var(--brand);
  box-shadow: 0 0 0 1.5px var(--surface); }   /* (a ring in the surface color: visible on a filled stretch too) */
.ws-ax { position: relative; height: calc(11px * var(--s)); }
.ws-ax b { position: absolute; top: 0; transform: translateX(-50%); color: var(--text-3); font-size: calc(9px * var(--s)); line-height: 1; font-weight: var(--fw-regular, 400); }
.ws-ax b:first-child { transform: none; }
.ws-ax b:last-child { transform: translateX(-100%); }`;
