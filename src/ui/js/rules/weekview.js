// The week view of the By time editor (rules/hours_editor.js): 7 day rows, Monday to Sunday, on a shared 24-hour
// scale with hour ticks. The hours of all windows are solid accent segments, and overnight windows continue in the
// next day's row (Sunday's in Monday's). Choosing a segment selects the window, handled by the editor.
// Exports: DAY_SHORT, segmentsOf, weekHtml, paintWeek.

const DAY = 1440;
export const DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const pct = (min) => `${(min / DAY) * 100}%`;
const toMin = (t) => {
  const m = /^(\d{1,2}):(\d{2})$/.exec(t);
  return m && +m[1] < 24 && +m[2] < 60 ? +m[1] * 60 + +m[2] : NaN;
};

/** The pieces of windows [{days, start, end}] as [{w: window index, d: day 0-6, a, b: minutes}]. Equal times are 24
 *  hours from the start, an end at or before the start is on the next day, and an incomplete time has no segment. */
export function segmentsOf(windows) {
  const out = [];
  windows.forEach((win, w) => {
    const a = toMin(win.start), e = toMin(win.end);
    if (!(a >= 0 && e >= 0)) return;
    for (const d of win.days) {
      if (a < e) { out.push({ w, d, a, b: e }); continue; }
      out.push({ w, d, a, b: DAY });
      const rest = a === e ? a : e;                 // the part after midnight: up to the end, or 24 h after the start
      if (rest > 0) out.push({ w, d: (d + 1) % 7, a: 0, b: rest });
    }
  });
  return out;
}

const GUIDES = [6, 12, 18].map((h) => `<b class="hw-g" style="left:${pct(h * 60)}"></b>`).join("");

/** The view: day names and their tracks, then the scale (a tick every hour, a time every 6 hours). */
export const weekHtml = () => `<div class="hw-week" data-week aria-hidden="true">` +
  DAY_SHORT.map((n, d) => `<span class="hw-dn">${n}</span><div class="hw-track" data-day="${d}">${GUIDES}</div>`).join("") +
  `<span></span><div class="hw-scale"><b class="hw-axis"></b>` +
  Array.from({ length: 25 }, (_, h) => `<i class="${h % 6 ? "" : "big"}" style="left:${pct(h * 60)}"></i>`).join("") +
  [0, 6, 12, 18, 24].map((h) => `<span style="left:${pct(h * 60)}">${String(h).padStart(2, "0")}:00</span>`).join("") + `</div></div>`;

/** Paint the segments of `windows` into view `week`, with window `selected` (an index) in full height on top. */
export function paintWeek(week, windows, selected) {
  const rows = Array.from({ length: 7 }, () => [[], []]);
  for (const s of segmentsOf(windows)) {
    const sel = s.w === selected;
    rows[s.d][sel ? 1 : 0].push(`<i class="hw-seg${sel ? " sel" : ""}" data-w="${s.w}" style="left:${pct(s.a)};width:${pct(s.b - s.a)}"></i>`);
  }
  week.querySelectorAll(".hw-track").forEach((track, d) => {
    const html = GUIDES + rows[d][0].join("") + rows[d][1].join("");
    if (track._html !== html) { track._html = html; track.innerHTML = html; }
  });
}
