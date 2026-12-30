// The Ctrl+K search: 1 dialog with 1 box over the pages, tabs, settings, items, groups, modes and actions
// (js/search_index.js). Up and Down choose a row. Enter opens the row, or runs the action through the same Api call
// and challenge as the action's button on the page.
// Reason: all pages, settings and list items can be opened from any page with a few keys.
// Exports: openSearch, toggleSearch, runEntry, jumpTo, findCard, findField.
import { iconImg, wireIconReady } from "./appicon.js";
import { ld } from "./bridge.js";
import { CANCELLED, guarded } from "./challenge.js";
import { isOpen, openDialog } from "./dialog.js";
import { closeMenu, isMenuOpen } from "./menu.js";
import { pauseBlocks } from "./pause_button.js";
import { router } from "./router.js";
import { action, refreshStatus, setLook } from "./shell.js";
import { KBD_CSS, keyHtml, openShortcuts } from "./shortcuts.js";
import { hueOf, symbolOf } from "./groupicons.js";
import { el, esc, ic, setText, toast } from "./ui.js";
import { fuzzyScore } from "./wordlist.js";
import { KIND_LABEL, actionEntries, cardEntries, dataEntries, pageEntries, rank } from "./search_index.js";

const FOCUSABLE = 'input:not(:disabled):not([type=hidden]), select:not(:disabled), textarea:not(:disabled), button:not(:disabled)';
const STYLE = `
.cs { display: grid; gap: var(--sp-2); }
.cs-list { display: grid; gap: 2px; max-height: min(calc(420px * var(--s)), 55vh); overflow-y: auto; }
.cs-row { display: flex; align-items: center; gap: var(--sp-3); padding: var(--sp-2) var(--sp-3); border-radius: var(--r-md); cursor: pointer; }
.cs-row[aria-selected="true"] { background: var(--surface-3); }
.cs-row .cs-ic { width: var(--app-icon); height: var(--app-icon); flex: none; display: inline-grid; place-items: center; color: var(--text-2); }
.cs-row .cs-tile { width: var(--app-icon); height: var(--app-icon); flex: none; border-radius: var(--r-sm); }
.cs-row .cs-tile .ic { width: calc(14px * var(--s)); height: calc(14px * var(--s)); }
.cs-row .cs-t { flex: 1; min-width: 0; display: grid; }
.cs-row .cs-t b { font-weight: var(--fw-semibold); }
.cs-row .cs-keys { flex: none; color: var(--text-2); font-size: var(--fs-sm); }
.cs-row .chip { flex: none; }
.cs-note { margin: 0; padding: var(--sp-2) var(--sp-3); color: var(--text-2); }
.cs-note:empty { display: none; }
.cs-foot { margin: 0; color: var(--text-2); }
.cs ${KBD_CSS}
.cs-flash { animation: cs-flash 1.4s var(--ease); }
@keyframes cs-flash { from { box-shadow: 0 0 0 3px var(--brand); } to { box-shadow: 0 0 0 3px transparent; } }`;

/** The style of the search and of the ring a jump draws, once in the document (the ring is drawn on any page). */
function ensureStyle() {
  if (document.getElementById("cs-style")) return;
  const style = document.createElement("style");
  style.id = "cs-style";
  style.textContent = STYLE;
  document.head.append(style);
}

const visible = (node) => !!node && node.isConnected && !node.closest("[hidden]");

/** The node with the best text match for `text` (all words found, small typos allowed, the shorter text on a tie), or
 *  null. */
function best(nodes, text, textOf) {
  let found = null, low = Infinity, len = Infinity;
  for (const node of nodes) {
    const own = textOf(node).trim(), score = fuzzyScore(text, own);
    if (score !== null && (score < low || (score === low && own.length < len))) { found = node; low = score; len = own.length; }
  }
  return found;
}

/** The card a jump names in a page: by its data-card, else by the h3 that fits its heading, else the whole page. */
export function findCard(host, jump) {
  if (jump.card) return [...host.querySelectorAll(`[data-card="${CSS.escape(jump.card)}"]`)].find(visible) || null;
  if (jump.heading) return best([...host.querySelectorAll("section.card")].filter(visible), jump.heading, (c) => (c.querySelector("h3") || {}).textContent || "");
  return host;
}

/** The row of `box` whose label fits `label` best, or null. */
export function findField(box, label) {
  return best([...box.querySelectorAll(".field")].filter(visible), label, (f) => (f.querySelector(".field-l b") || {}).textContent || "");
}

/** test() each frame until it gives something or `ms` pass. */
function waitFor(test, ms = 5000) {
  return new Promise((resolve) => {
    const end = performance.now() + ms;
    const step = () => {
      const found = test();
      if (found || performance.now() > end) resolve(found || null);
      else requestAnimationFrame(step);
    };
    step();
  });
}

/** Open the page (and tab) of a setting, then scroll to its row or card, ring it and put the focus in it. */
export async function jumpTo(jump) {
  router.go(jump.page, jump.tab ? { tab: jump.tab } : undefined);
  const host = await waitFor(() => {
    const h = document.querySelector(`.page-host[data-page="${jump.page}"]`);
    const ready = h && !h.hidden && (router.state(jump.page) || {}).status === "ready" && !h.querySelector(".page-skeleton, .bk-sk");
    return ready && findCard(h, jump) ? h : null;
  });
  if (!host) return null;
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));       // (the page's load has painted)
  const box = findCard(host, jump);
  const row = jump.field ? findField(box, jump.field) : null;
  const target = row || box;
  target.scrollIntoView({ block: row ? "center" : "start" });
  target.classList.remove("cs-flash");
  void target.offsetWidth;
  target.classList.add("cs-flash");
  const control = target.querySelector(FOCUSABLE);
  if (control) control.focus({ preventScroll: true });
  return target;
}

async function stopMode() {
  try {
    const res = await guarded(ld.call("mode_stop"));
    if (res !== CANCELLED && res && res.message) toast(res.message);
  } catch (err) {
    toast(err.message || "The action failed.");
  }
}

async function unlockToEdit() {
  try {
    if ((await guarded(ld.call("antibypass_unlock_to_edit"))) !== CANCELLED) await refreshStatus();
  } catch (err) {
    toast(err.message || "The action failed.");
  }
}

/** The Enter action of an entry (`run` in js/search_index.js). */
export async function runEntry(entry) {
  const run = entry.run || {};
  if (run.go) return router.go(...run.go);
  if (run.jump) return jumpTo(run.jump);
  if (run.item != null) return (await import("./pages/blocking.js")).editItem(run.item);
  if (run.group != null) return (await import("./pages/blocking.js")).editGroup(run.group);
  if (run.mode) return router.go("modes", { start: run.mode });
  if (run.call) return action(run.call);
  if (run.pause) return pauseBlocks(refreshStatus);
  if (run.stopMode) return stopMode();
  if (run.unlock) return unlockToEdit();
  if (run.emergency) return (await import("./emergency.js")).openEmergency({ onDone: (r) => { if (r && r.text) toast(r.text); } });
  if (run.shortcuts) return openShortcuts();
  if (run.theme) return setLook({ theme: run.theme }).catch(() => {});
  return null;
}

/** The picture of a row: an item's own icon, a group's tile in its color, an action's or mode's tile in its kind's color
 *  (white glyph), or the plain glyph of a page or setting (as in the sidebar). */
function picHtml(entry) {
  if (entry.app) return `<span class="aic">${iconImg(entry.app.k, entry.app.n)}</span>`;
  if (entry.look) return `<span class="kic cs-tile hue-${hueOf(entry.look.color)}">${ic(symbolOf(entry.look.icon))}</span>`;
  if (entry.tile) return `<span class="kic cs-tile ${entry.tile}">${ic(entry.icon || "search")}</span>`;
  return `<span class="cs-ic">${ic(entry.icon || "search")}</span>`;
}

function rowHtml(entry, i) {
  const pic = picHtml(entry);
  return `<div class="cs-row" role="option" id="cs-o-${i}" data-i="${i}" aria-selected="false">${pic}` +
    `<span class="cs-t"><b class="ellip">${esc(entry.title)}</b>${entry.sub ? `<span class="ellip small muted">${esc(entry.sub)}</span>` : ""}</span>` +
    `${entry.keys ? `<span class="cs-keys">${keyHtml(entry.keys)}</span>` : ""}<span class="chip chip-soft chip-xs">${KIND_LABEL[entry.kind]}</span></div>`;
}

let open = null;           // the search's dialog handle while it is open

/** Open the search. Returns null while another dialog is open. */
export function openSearch() {
  if (open) return open;
  if (isOpen()) return null;
  if (isMenuOpen()) closeMenu();
  ensureStyle();
  const body = el(`<div class="cs">
    <div class="search search-lg">${ic("search")}<input class="input" type="text" data-k="q" autofocus placeholder="Pages, settings, items, groups, modes and actions" aria-label="Search everything" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls="cs-list"></div>
    <div class="cs-list" id="cs-list" role="listbox" aria-label="Results"></div>
    <p class="cs-note small" data-k="note" role="status"></p>
    <p class="cs-foot small"><kbd>Up</kbd> <kbd>Down</kbd> choose · <kbd>Enter</kbd> opens · <kbd>Esc</kbd> closes</p></div>`);
  const input = body.querySelector("input"), list = body.querySelector(".cs-list"), note = body.querySelector('[data-k="note"]');
  let entries = [...actionEntries(ld.status), ...pageEntries(), ...cardEntries()];
  let shown = [], active = -1, frame = 0, loading = true;

  function mark(i) {
    active = i;
    for (const row of list.children) row.setAttribute("aria-selected", String(+row.dataset.i === i));
    if (i >= 0) { list.children[i].scrollIntoView({ block: "nearest" }); input.setAttribute("aria-activedescendant", `cs-o-${i}`); }
    else input.removeAttribute("aria-activedescendant");
  }

  function paint() {
    frame = 0;
    shown = rank(entries, input.value);
    list.innerHTML = shown.map(rowHtml).join("");
    if (note.dataset.error !== "1") setText(note, shown.length ? "" : loading ? "Searching your list" : "No matches");
    mark(shown.length ? 0 : -1);
  }

  function pick(i) {
    const entry = shown[i];
    if (!entry) return;
    handle.close("run");
    runEntry(entry);
  }

  input.addEventListener("input", () => { if (!frame) frame = requestAnimationFrame(paint); });
  input.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && shown.length) {
      e.preventDefault();
      mark((active + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (frame) { cancelAnimationFrame(frame); paint(); }
      pick(active);
    }
  });
  list.addEventListener("mousedown", (e) => e.preventDefault());                   // (the focus is still in the box)
  list.addEventListener("click", (e) => { const row = e.target.closest(".cs-row"); if (row) pick(+row.dataset.i); });
  list.addEventListener("mousemove", (e) => { const row = e.target.closest(".cs-row"); if (row && +row.dataset.i !== active) mark(+row.dataset.i); });

  const offIcons = wireIconReady(ld.on, body);
  const handle = openDialog({ key: "search", title: "Search", body, wide: true, onClose: () => { open = null; offIcons(); } });
  if (!handle) { offIcons(); return null; }
  open = handle;
  paint();
  ld.call("search_index").then((index) => {
    loading = false;
    if (open !== handle) return;
    entries = entries.concat(dataEntries(index));
    paint();
  }).catch((err) => {
    loading = false;
    if (open !== handle) return;
    note.dataset.error = "1";
    setText(note, err.message || "Your items, groups and modes could not be read.");
    paint();
  });
  return handle;
}

/** Ctrl+K: open the search, or close it when it is open. */
export function toggleSearch() {
  if (open) { open.close(); return null; }
  return openSearch();
}
