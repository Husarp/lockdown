// The By time editor (R19): Allow only / Block, the week view of all windows (rules/weekview.js), 1 row per window
// (day toggles, From and To, the range control, remove), Add window, and the Presets menu for the selected window.
// rules/editors.js createEditor builds the editor, and summary.js reads and checks the form.
// Exports: hoursEditor, readTime.
import { check as checkbox, days as dayChips, ic, seg, stepper, tp } from "../ui.js";
import { openMenu } from "../menu.js";
import { QUICK, barHtml, clockOf, paintBar, wireBar } from "./hoursbar.js";
import { paintWeek, weekHtml } from "./weekview.js";
import { $, $$, errP, getSeg, hint, setSeg } from "./editor_parts.js";

const ALL_DAY = "00:00-00:00";
const toMin = (t) => { const m = /^(\d{1,2}):(\d{2})$/.exec(t); return m ? +m[1] * 60 + +m[2] : NaN; };

/** The "hh:mm" of a time picker, padded. An incomplete time is returned as typed for the error message. */
export function readTime(box) {
  const h = $(box, ".tp-h").value.trim(), m = $(box, ".tp-m").value.trim();
  return h && m ? `${h.padStart(2, "0")}:${m.padStart(2, "0")}` : `${h}:${m}`;
}

const windowRow = (w) => `<div class="win-row hw-row" data-win role="group">${dayChips(Array.from({ length: 7 }, (_, i) => w.days.includes(i)))}` +
  `<span class="hw-times">${tp(w.start, "From")}<span class="range-to">to</span>${tp(w.end, "To")}<span class="hw-next"><span class="small faint" data-next hidden>ends next day</span></span></span>` +
  `${barHtml()}<button type="button" class="icon-btn icon-btn-sm" data-remove aria-label="Remove this time window">${ic("trash")}</button></div>`;

export function hoursEditor(root, { shared }) {
  root.innerHTML = `<div class="rule-row">${seg("mode", [["allow", "Allow only"], ["block", "Block"]], "allow", 'aria-label="Allow only or Block"')}</div>` +
    hint("Allow only: the site or app is open only in these times. Block: the site or app is blocked in these times. An end before the start is overnight (22:00 to 07:00).") +
    weekHtml() + `<div class="hw-list" data-windows></div>${errP("windows")}` +
    `<div class="rule-row"><button type="button" class="btn btn-sm" data-add>${ic("plus")}Add window</button>` +
    `<button type="button" class="btn btn-sm" data-presets aria-haspopup="menu" aria-expanded="false">Presets${ic("chev-d")}</button></div>` +
    `<div class="rule-row"><span>During blocked times, still allow</span>${stepper(0, "minutes", { step: 5, min: 0, max: 1440, label: "Minutes still allowed in a blocked time" })}</div>${errP("allowance")}` +
    hint("0 = fully blocked. Any other number is the minutes allowed in each blocked period.") +
    (shared ? `<div class="rule-row">${checkbox("1 shared allowance for all members", true, "data-pot")}</div>` +
      hint("On: all members use the same minutes. Off: each member has separate minutes.") : "");
  const list = $(root, "[data-windows]"), week = $(root, "[data-week]"), mode = $(root, ".seg");
  const allowance = $(root, ".stepper input"), presets = $(root, "[data-presets]");
  const rows = () => $$(list, "[data-win]");
  let sel = null;                       // the selected window's row: the presets fill it, the week view draws it on top
  const readWindow = (row) => ({
    days: $$(row, ".days button").map((b, i) => (b.getAttribute("aria-pressed") === "true" ? i : -1)).filter((i) => i >= 0),
    start: readTime($$(row, ".tp")[0]), end: readTime($$(row, ".tp")[1]),
  });
  /** The week view and the selected row follow the rows. */
  const paint = () => {
    const all = rows();
    if (!all.includes(sel)) sel = all[0] || null;
    for (const r of all) r.classList.toggle("sel", r === sel && all.length > 1);
    paintWeek(week, all.map(readWindow), all.indexOf(sel));
  };
  const select = (row) => { if (row && row !== sel) { sel = row; paint(); } };
  const refresh = (row) => {           // the note and the range control follow the boxes
    const start = readTime($$(row, ".tp")[0]), end = readTime($$(row, ".tp")[1]);
    const a = toMin(start), b = toMin(end), next = $(row, "[data-next]");
    next.textContent = b === 0 ? "ends at midnight" : "ends next day";     // an end at or before the start runs past midnight
    next.hidden = !(a >= 0 && b >= 0 && b <= a) || (a === 0 && b === 0);
    paintBar(row, start, end);
  };
  const setTime = (box, t) => { $(box, ".tp-h").value = t.slice(0, 2); $(box, ".tp-m").value = t.slice(3, 5); };
  /** Set the times of a preset. Choosing All day again restores the replaced times (09:00 to 17:00 by default). */
  const quick = (row, v) => {
    const [from, to] = $$(row, ".tp"), cur = `${readTime(from)}-${readTime(to)}`;
    let next = v;
    if (v === ALL_DAY && cur === ALL_DAY) next = row.dataset.before || "09:00-17:00";
    else if (cur !== ALL_DAY && /^\d\d:\d\d-\d\d:\d\d$/.test(cur)) row.dataset.before = cur;
    setTime(from, next.slice(0, 5));
    setTime(to, next.slice(6));
    refresh(row);
    paint();
  };
  const openPresets = (touch) => {
    const row = sel || rows()[0];
    if (!row) return;
    const [from, to] = $$(row, ".tp"), cur = `${readTime(from)}-${readTime(to)}`, all = rows();
    const done = () => presets.setAttribute("aria-expanded", "false");
    presets.setAttribute("aria-expanded", "true");
    openMenu(presets, [...(all.length > 1 ? [{ heading: `Window ${all.indexOf(row) + 1}` }] : []),
      ...QUICK.map(([label, a, b]) => ({ label, checked: cur === `${a}-${b}`,
        onClick: () => { done(); quick(row, `${a}-${b}`); touch(); presets.focus(); } }))], { onClose: done });
  };
  wireBar(list, (row, which, min) => {
    const box = $$(row, ".tp")[which === "start" ? 0 : 1];
    setTime(box, clockOf(min));
    $(box, ".tp-h").dispatchEvent(new Event("input", { bubbles: true }));     // the editor's own path: refresh, check, onChange
  });
  list.addEventListener("focusin", (e) => select(e.target.closest("[data-win]")));
  list.addEventListener("pointerdown", (e) => select(e.target.closest("[data-win]")));
  week.addEventListener("click", (e) => { const s = e.target.closest(".hw-seg"); if (s) select(rows()[+s.dataset.w]); });
  const renumber = () => rows().forEach((r, i) => r.setAttribute("aria-label", `Time window ${i + 1}`));
  return {
    fill(form) {
      list.innerHTML = form.windows.map(windowRow).join("");
      rows().forEach(refresh);
      renumber();
      sel = rows()[0] || null;
      paint();
      setSeg(mode, form.mode);
      allowance.value = form.allowance;
      if (shared) $(root, "[data-pot]").checked = form.pot !== false;
    },
    read() {
      return { mode: getSeg(mode), windows: rows().map(readWindow), allowance: allowance.value, ...(shared ? { pot: $(root, "[data-pot]").checked } : {}) };
    },
    edited(e) {
      const row = e.target.closest && e.target.closest("[data-win]");
      if (row) { refresh(row); paint(); }
    },
    click(e, touch) {
      if (e.target.closest("[data-add]")) {
        list.insertAdjacentHTML("beforeend", windowRow({ days: [0, 1, 2, 3, 4, 5, 6], start: "09:00", end: "17:00" }));
        renumber();
        const added = rows().pop();
        refresh(added);
        sel = added;
        paint();
        $(added, ".tp-h").focus();
        touch();
      } else if (e.target.closest("[data-remove]")) {
        const row = e.target.closest("[data-win]"), at = rows().indexOf(row);
        row.remove();
        if (sel === row) sel = rows()[Math.max(0, at - 1)] || null;
        renumber();
        paint();
        $(root, "[data-add]").focus();
        touch();
      } else if (e.target.closest("[data-presets]")) {
        openPresets(touch);
      }
    },
    locate(field) {
      const w = /^windows\.(\d+)$/.exec(field);
      if (w) return { zone: "windows", marks: rows().slice(+w[1], +w[1] + 1) };
      if (field === "allowance") return { zone: "allowance", marks: [allowance] };
      return { zone: "windows", marks: field === "windows" ? rows() : [] };
    },
    focus: () => $(root, ".seg button[aria-pressed=true]").focus(),
  };
}
