// The apps and sites of 1 chart mark in a dialog. A click on a stretch of the Today strip, a day's bar or trend
// point, a heat-map cell, an hour's bar or a part of the split calls `usage_details` (webapi/usage_details.py). Rows:
// the icon, the name, the category chip (category list of the shared app menu, with the challenge decided in Python),
// the time, the switches and a button for Screen Time.
// Defines: openUsageDetails, spanOf, rowHtml, numbers.
import { ld } from "./bridge.js";
import { iconImg, wireIconReady } from "./appicon.js";
import { openAppMenu } from "./appmenu.js";
import { openDialog } from "./dialog.js";
import { esc, ic, toast } from "./ui.js";

const STYLE = `
.ud-sub { margin: 0 0 var(--sp-3); color: var(--text-2); font-size: var(--fs-sm); }
.ud-list { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto auto; column-gap: var(--sp-3);
  max-height: min(58vh, calc(520px * var(--s))); overflow-y: auto; }
.ud-row { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid; align-items: center;
  min-height: calc(44px * var(--s)); padding: var(--sp-1) 0; }   /* (one grid for every row: the chips and numbers line up) */
.ud-row + .ud-row { border-top: 1px solid var(--line); }
.ud-nm { display: grid; min-width: 0; line-height: 1.3; }
.ud-nm b { font-weight: var(--fw-semibold); overflow-wrap: anywhere; }
.ud-nm span { color: var(--text-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.ud-chip { display: inline-flex; align-items: center; gap: var(--sp-1); height: calc(26px * var(--s)); padding: 0 var(--sp-2);
  border: 0; border-radius: var(--r-pill); background: var(--surface-3); color: var(--text); font: inherit; font-size: var(--fs-sm);
  cursor: pointer; white-space: nowrap; justify-self: start; }
.ud-chip::before { content: ""; flex: none; width: calc(8px * var(--s)); height: calc(8px * var(--s)); border-radius: 50%; background: var(--c, var(--text-3)); }
.ud-chip .ic { width: calc(12px * var(--s)); height: calc(12px * var(--s)); color: var(--text-2); }
.ud-chip:hover { background: color-mix(in srgb, var(--surface-3), var(--text) 8%); }
.ud-chip:focus-visible { outline: 2px solid var(--brand); outline-offset: 1px; }
.ud-num { display: grid; justify-items: end; line-height: 1.3; font-variant-numeric: tabular-nums; white-space: nowrap; }
.ud-num b { font-weight: var(--fw-semibold); }
.ud-num span { color: var(--text-2); font-size: var(--fs-sm); }
.ud-more, .ud-none { margin: var(--sp-3) 0 0; color: var(--text-2); font-size: var(--fs-sm); }
.ud-more[hidden], .ud-none[hidden] { display: none; }
`;

let seq = 0;
let iconsWired = false;

function ensureStyle() {
  if (document.getElementById("ud-css")) return;
  const style = document.createElement("style");
  style.id = "ud-css";
  style.textContent = STYLE;
  document.head.append(style);
}

// ---------------------------------------------------------------- pure helpers (node tests)

/** A stretch of a day timeline (data-pick "start,len,kind", minutes from midnight) as a usage_details query on `date`. */
export function spanOf(date, pick) {
  const [start, len] = String(pick).split(",").map(Number);
  const at = (minutes) => {
    const d = new Date(`${date}T00:00:00Z`);
    d.setUTCMinutes(minutes);
    return d.toISOString().slice(0, 16).replace("T", " ");
  };
  return { from: at(start), to: at(start + len) };
}

/** The 2 numbers of a row, the sorted one first: [strong, quiet]. */
export function numbers(r, sort) {
  const sw = r.switches ? `${r.switches} switch${r.switches === 1 ? "" : "es"}` : "";
  return sort === "switches" ? [sw || "0 switches", r.time] : [r.time, sw];
}

/** One row of the list (every value escaped). */
export function rowHtml(r, sort = "time") {
  const [strong, quiet] = numbers(r, sort);
  const sub = r.kind === "app" ? (r.display.toLowerCase() === r.name.toLowerCase() ? "app" : r.name) : "website";
  return `<div class="ud-row" role="listitem" data-key="${esc(r.key)}">`
    + `<span class="aic">${iconImg(r.kind, r.name)}</span>`
    + `<span class="ud-nm"><b>${esc(r.display)}</b><span>${esc(sub)}</span></span>`
    + `<button class="ud-chip" type="button" data-act="cat" style="--c:${esc(r.color)}" aria-label="Category: ${esc(r.cat_name)}, change"><span>${esc(r.cat_name)}</span>${ic("chev-d")}</button>`
    + `<span class="ud-num"><b>${esc(strong)}</b><span>${esc(quiet)}</span></span>`
    + `<button class="icon-btn icon-btn-sm" type="button" data-act="open" aria-label="Open ${esc(r.display)} in Screen Time" title="Open in Screen Time">${ic("chart")}</button>`
    + `</div>`;
}

// ---------------------------------------------------------------- the dialog

function paint(body, d, sort) {
  body.querySelector(".ud-sub").textContent = d.sub;
  body.querySelector(".ud-list").innerHTML = d.rows.map((r) => rowHtml(r, sort)).join("");
  const more = body.querySelector(".ud-more");
  more.hidden = !d.more;
  more.textContent = d.more ? `${d.more} more with less time.` : "";
  const none = body.querySelector(".ud-none");
  none.hidden = d.rows.length > 0;
  none.textContent = d.rolled ? "This day has only daily totals, without hours." : "Nothing was recorded in this time.";
  body._rows = new Map(d.rows.map((r) => [r.key, r]));
  body._d = d;
}

/** The Screen Time page for this reply: the Calendar for a day, else the Apps tab for the range (null: older than 30
 *  days). */
function screenTimeOf(d, row) {
  if (row && d.range) return { tab: row.kind === "app" ? "apps" : "websites", range: d.range };
  if (d.day) return { tab: "calendar", day: d.day };
  if (d.range) return { tab: "apps", range: d.range };
  return null;
}

/**
 * Request the details of `query` and show the dialog. `go(page, opts)` is the router function for the Screen Time
 * buttons. Returns the dialog handle, or null without a reply or after a newer click.
 */
export async function openUsageDetails(query, { go } = {}) {
  ensureStyle();
  const dlg = document.getElementById("dlg");
  if (!iconsWired && dlg) { iconsWired = true; wireIconReady(ld.on, dlg); }      // (icons loaded later, in the in-page dialog)
  const my = ++seq;
  const sort = query && query.sort === "switches" ? "switches" : "time";
  let d;
  try {
    d = await ld.call("usage_details", query);
  } catch (err) {
    if (my === seq) toast((err && err.message) || "The details couldn't be loaded.");
    return null;
  }
  if (my !== seq) return null;
  const body = document.createElement("div");
  body.className = "ud";
  body.innerHTML = `<p class="ud-sub"></p><div class="ud-list" role="list"></div><p class="ud-more" hidden></p><p class="ud-none" hidden></p>`;
  const where = screenTimeOf(d, null);
  const handle = openDialog({
    key: "usage-details", title: d.title, body, wide: true,
    buttons: [
      ...(where && go ? [{ label: "Open in Screen Time", value: "open" }] : []),
      { label: "Close", kind: "primary" },
    ],
  });
  if (!handle) return null;
  paint(body, d, sort);
  handle.done.then((v) => { if (v === "open") go("screentime", where); });
  const again = () => openUsageDetails(query, { go });
  const refresh = async () => {
    try {
      const next = await ld.call("usage_details", query);
      if (body.isConnected) paint(body, next, sort);
    } catch (_) { /* the rows are unchanged */ }
  };
  body.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-act]");
    const row = btn && btn.closest(".ud-row");
    const r = row && body._rows.get(row.dataset.key);
    if (!r) return;
    if (btn.dataset.act === "cat") {
      openAppMenu(btn, { kind: r.kind, name: r.name, display: r.display, path: r.path || null },
        { start: "category", onDone: () => refresh(), restore: again });
    } else if (btn.dataset.act === "open" && go) {
      const to = screenTimeOf(body._d, r);
      if (to) { handle.close("row"); go("screentime", to); }
    }
  });
  return handle;
}
