// The range control of a By time window (rules/hours_editor.js): a 24-hour track with From and To handles. Dragging a
// handle or pressing the arrow keys changes the From and To boxes in 15-minute steps, and typed times move the
// handles. QUICK is the list for the editor's Presets menu.
// Exports: STEP, QUICK, clockOf, barHtml, paintBar, wireBar.

export const STEP = 15;                      // minutes per drag step and per arrow key
const HOUR = 60, DAY = 1440;

/** [label, start, end]. All day is 00:00 to 00:00: the backend reads equal times as 24 hours from the start. */
export const QUICK = [["All day", "00:00", "00:00"], ["Work hours", "09:00", "17:00"], ["Evening", "17:00", "22:00"], ["Night", "22:00", "07:00"]];

const pad = (n) => String(n).padStart(2, "0");
/** Minutes after midnight as "hh:mm". 1440, the right end of the bar, is "00:00". */
export const clockOf = (min) => `${pad(Math.floor((min % DAY) / HOUR))}:${pad(min % HOUR)}`;
const toMin = (t) => {
  const m = /^(\d{1,2}):(\d{2})$/.exec(t);
  return m && +m[1] < 24 && +m[2] < 60 ? +m[1] * HOUR + +m[2] : NaN;
};

/** The track with 2 fills (an overnight window wraps past the right end) and the From and To handles. The week view
 *  above the windows carries the hour scale. */
export const barHtml = () => `<div class="hb" data-bar><div class="hb-track"><i class="hb-fill"></i><i class="hb-fill"></i>` +
  `<span class="hb-h" data-h="start" role="slider" tabindex="0" aria-label="From" aria-valuemin="0" aria-valuemax="${DAY - STEP}"></span>` +
  `<span class="hb-h" data-h="end" role="slider" tabindex="0" aria-label="To" aria-valuemin="${STEP}" aria-valuemax="${DAY}"></span></div></div>`;

const place = (h, min) => {
  h.style.left = `${(min / DAY) * 100}%`;
  h.setAttribute("aria-valuenow", String(min));
  h.setAttribute("aria-valuetext", min === DAY ? "24:00" : clockOf(min));
};
const fill = (f, a, b) => {
  f.hidden = b <= a;
  f.style.left = `${(a / DAY) * 100}%`;
  f.style.width = `${((b - a) / DAY) * 100}%`;
};

/** Paints window `row`'s track for the "hh:mm" times in its boxes. A half-typed time hides the fills and handles until
 *  it is whole again. */
export function paintBar(row, start, end) {
  const bar = row.querySelector("[data-bar]");
  if (!bar) return;
  const [hs, he] = bar.querySelectorAll(".hb-h"), [f1, f2] = bar.querySelectorAll(".hb-fill");
  const a = toMin(start), e = toMin(end), ok = a >= 0 && e >= 0;
  bar.classList.toggle("hb-off", !ok);
  if (!ok) return;
  const b = e === 0 ? DAY : e;               // an end at 00:00 is midnight, drawn at the right end
  place(hs, a);
  place(he, b);
  if (a === e) { fill(f1, 0, DAY); fill(f2, 0, 0); }          // equal times: 24 hours
  else if (a < b) { fill(f1, a, b); fill(f2, 0, 0); }
  else { fill(f1, a, DAY); fill(f2, 0, b); }                  // overnight
}

const stepUp = (v) => Math.floor(v / STEP) * STEP + STEP;   // from 09:07 the next step up is 09:15
const stepDown = (v) => Math.ceil(v / STEP) * STEP - STEP;  // and the next step down is 09:00
const limits = (h) => [+h.getAttribute("aria-valuemin"), +h.getAttribute("aria-valuemax")];
const clamp = (h, v) => { const [lo, hi] = limits(h); return Math.min(hi, Math.max(lo, v)); };
const valueOf = (h) => +h.getAttribute("aria-valuenow");

/** Pointer and keyboard input on every bar inside `list`. `write(row, which, minutes)` puts the time in that window's
 *  "start" or "end" box. Pressing on the track moves the nearer handle to that spot. */
export function wireBar(list, write) {
  list.addEventListener("pointerdown", (ev) => {
    const track = ev.target.closest && ev.target.closest(".hb-track");
    if (!track || ev.button !== 0 || track.closest(".hb-off")) return;
    const row = track.closest("[data-win]"), [hs, he] = track.querySelectorAll(".hb-h");
    const at = (x) => { const r = track.getBoundingClientRect(); return Math.round((((x - r.left) / r.width) * DAY) / STEP) * STEP; };
    const onHandle = ev.target.closest(".hb-h");
    const h = onHandle || (Math.abs(at(ev.clientX) - valueOf(hs)) <= Math.abs(at(ev.clientX) - valueOf(he)) ? hs : he);
    const move = (e) => { const v = clamp(h, at(e.clientX)); if (v !== valueOf(h)) write(row, h.dataset.h, v); };
    const stop = () => {
      track.removeEventListener("pointermove", move);
      track.removeEventListener("pointerup", stop);
      track.removeEventListener("pointercancel", stop);
    };
    ev.preventDefault();
    h.focus({ preventScroll: true });
    track.setPointerCapture(ev.pointerId);
    track.addEventListener("pointermove", move);
    track.addEventListener("pointerup", stop);
    track.addEventListener("pointercancel", stop);
    if (!onHandle) move(ev);
  });
  list.addEventListener("keydown", (e) => {
    const h = e.target.closest && e.target.closest(".hb-h");
    if (!h || h.closest(".hb-off")) return;
    const v = valueOf(h), [lo, hi] = limits(h);
    const to = { ArrowRight: stepUp(v), ArrowUp: stepUp(v), ArrowLeft: stepDown(v), ArrowDown: stepDown(v),
      PageUp: stepUp(v) + HOUR - STEP, PageDown: stepDown(v) - HOUR + STEP, Home: lo, End: hi }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = clamp(h, to), jump = e.key === "Home" || e.key === "End";
    if (next !== v && (jump || (next - v) * (to - v) > 0)) write(h.closest("[data-win]"), h.dataset.h, next);
  });
}
