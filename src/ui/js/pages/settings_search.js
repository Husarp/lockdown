// Settings > Search: 1 box per search cap. The labels and gray lines are from Python (search_limits.py CARD, sent by
// settings_get as search_fields). 0 shows all matches. Saving a cap needs no challenge.
// Exports: searchCard, fillSearch, capValue, saveSearch.
import { ld } from "../bridge.js";
import { esc, field, kic, toast } from "../ui.js";

const STYLE = `<style>.set .set-num { width: calc(96px * var(--s)); height: var(--control-h-sm); font-size: var(--fs-sm); text-align: right; }</style>`;
let saved = {};         // the last caps from Python, used to restore a refused box

/** The Search card. fillSearch builds its rows from Python's list of caps. */
export function searchCard() {
  return `${STYLE}<section class="card" data-card="search">
    <header class="card-h">${kic("k-brand", "search")}<h3>Search</h3></header>
    <div class="card-b" style="padding:0"><div class="set-caps"></div>
      <p class="set-note">Maximum number of matches in the lists. 0 shows all matches.</p>
    </div></section>`;
}

const box = (f) => `<input class="input set-num" type="text" inputmode="numeric" maxlength="6" autocomplete="off" spellcheck="false" data-k="search-${esc(f.field)}" aria-label="${esc(f.label)}">`;

/** Build the rows of `fields` ([{field, label, note}]) once, then fill the boxes with the saved `limits` ({field:
 *  cap}). The text of a focused box is not changed. */
export function fillSearch(root, limits, fields) {
  saved = { ...limits };
  const rows = root.querySelector('[data-card="search"] .set-caps');
  if (fields && !rows.childElementCount) rows.innerHTML = fields.map((f) => field(esc(f.label), esc(f.note), box(f))).join("");
  for (const input of rows.querySelectorAll("input[data-k]")) {
    const value = String(saved[input.dataset.k.slice("search-".length)]);
    if (input !== document.activeElement && input.value !== value) input.value = value;
  }
}

/** The value of a box for saving: a whole number, or the typed text (Python answers with the error). */
export function capValue(text) {
  const t = String(text == null ? "" : text).trim();
  return /^\d{1,6}$/.test(t) ? Number(t) : t;
}

/** Save the cap in `box` and fill the boxes from Python's answer. A refusal shows Python's message and restores the
 *  saved cap. */
export async function saveSearch(root, box) {
  const k = box.dataset.k.slice("search-".length);
  try {
    const r = await ld.call("set_search_limits", { [k]: capValue(box.value) });
    fillSearch(root, r.search_limits);
    box.value = String(r.search_limits[k]);
  } catch (err) {
    box.value = String(saved[k] ?? 0);
    toast((err && err.message) || "The setting could not be saved.");
  }
}
