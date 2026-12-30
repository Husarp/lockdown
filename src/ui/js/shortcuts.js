// The keyboard shortcuts of the window and their list: Ctrl+K for search, Ctrl+N for a new block, Ctrl+F for the
// page's search box, Ctrl+1 to Ctrl+9 for the sidebar pages, ? for the list. The list includes the shortcuts on the
// controls of the current page (aria-keyshortcuts).
// Reason: frequent actions have a key, and 1 list shows all keys.
// Exports: KBD_CSS, TEXT_SHORTCUTS, globalShortcuts, keyText, keyHtml, shortcutOf, pageShortcuts, openShortcuts, initShortcuts.
import { isOpen, openDialog } from "./dialog.js";
import { NAV, PAGE_IDS, router } from "./router.js";
import { esc } from "./ui.js";

const NAMES = { Control: "Ctrl", Escape: "Esc", Meta: "Win", ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right" };

/** The rows of the list that work in every page: [aria-keyshortcuts value, what it does]. */
export function globalShortcuts() {
  return [
    ["Control+K", "Search pages, settings, items, groups, modes and actions"],
    ["Control+N", "Add a block"],
    ["Control+F", "Page search box, or search everything"],
    ...NAV.filter(Boolean).slice(0, 9).map((n, i) => [`Control+${i + 1}`, `Open ${n.title}`]),
    ["Escape", "Close a pop-up, or go back to the page before"],
    ["?", "Show this list"],
  ];
}

export const TEXT_SHORTCUTS = [
  ["Control+Z", "Undo"],
  ["Control+Y", "Redo"],
  ["Control+Backspace", "Delete the word before the cursor"],
  ["Control+A", "Select all the text"],
];

const splitKeys = (value) => String(value || "").trim().split(/\s+/).filter(Boolean).map((one) => one.split("+").map((k) => NAMES[k] || k));
/** "Control+K" -> "Ctrl + K", "Control+A Meta+A" -> "Ctrl + A or Win + A". */
export const keyText = (value) => splitKeys(value).map((keys) => keys.join(" + ")).join(" or ");
/** The same as <kbd> keys: <kbd>Ctrl</kbd> + <kbd>K</kbd>. */
export const keyHtml = (value) => splitKeys(value).map((keys) => keys.map((k) => `<kbd>${esc(k)}</kbd>`).join(" + ")).join(" or ");

/** The shortcut of a keydown: {id: "search" | "add" | "find" | "help"} or {id: "page", n: 1-9}, else null. `inText`:
 *  the focus is in a text box and ? is typed text. Keys with Alt are never a shortcut (AltGr is Ctrl + Alt). */
export function shortcutOf(e, inText = false) {
  if (e.altKey) return null;
  const ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && !e.shiftKey) {
    const code = e.code || "";
    const letter = /^[a-z]$/i.test(e.key) ? e.key.toLowerCase() : /^Key[A-Z]$/.test(code) ? code.slice(3).toLowerCase() : "";
    if (letter === "k") return { id: "search" };
    if (letter === "n") return { id: "add" };
    if (letter === "f") return { id: "find" };
    const digit = /^Digit[1-9]$/.test(code) ? Number(code.slice(5)) : /^[1-9]$/.test(e.key) ? Number(e.key) : 0;
    if (digit) return { id: "page", n: digit };
    return null;
  }
  return !ctrl && e.key === "?" && !inText ? { id: "help" } : null;
}

/** [keys, what] for each control in `host` that names its shortcut (aria-keyshortcuts) and is not hidden, each once. */
export function pageShortcuts(host) {
  const seen = new Set(), out = [];
  for (const node of host ? host.querySelectorAll("[aria-keyshortcuts]") : []) {
    if (node.closest("[hidden]")) continue;
    const keys = node.getAttribute("aria-keyshortcuts").trim();
    const what = (node.getAttribute("aria-label") || node.title || node.textContent || "").trim();
    if (!keys || !what || seen.has(`${keys}|${what}`)) continue;
    seen.add(`${keys}|${what}`);
    out.push([keys, what]);
  }
  return out;
}

export const KBD_CSS = `kbd { display: inline-block; min-width: calc(20px * var(--s)); padding: 0 var(--sp-1); border: 1px solid var(--line-strong);
  border-radius: var(--r-sm); background: var(--surface-2); color: var(--text); font: var(--fw-semibold) var(--fs-cap)/1.7 var(--font); text-align: center; }`;

const STYLE = `<style>
.ks { display: grid; gap: var(--sp-4); }
.ks h3 { margin: 0 0 var(--sp-2); }
.ks-list { display: grid; grid-template-columns: minmax(calc(112px * var(--s)), max-content) minmax(0, 1fr); gap: var(--sp-2) var(--sp-4); align-items: center; margin: 0; }
.ks-list dt { white-space: nowrap; }
.ks-list dd { margin: 0; color: var(--text-2); }
.ks ${KBD_CSS}
</style>`;

const visibleHost = (doc) => doc.querySelector(".page-host:not([hidden])");

/** The list: shortcuts for all pages, for the current page and for text boxes. */
export function openShortcuts(doc = document) {
  const local = pageShortcuts(visibleHost(doc));
  const list = (rows) => `<dl class="ks-list">${rows.map(([keys, what]) => `<dt>${keyHtml(keys)}</dt><dd>${esc(what)}</dd>`).join("")}</dl>`;
  const body = `${STYLE}<div class="ks"><section><h3 class="cap">Everywhere</h3>${list(globalShortcuts())}</section>` +
    (local.length ? `<section><h3 class="cap">On this page</h3>${list(local)}</section>` : "") +
    `<section><h3 class="cap">In text boxes</h3>${list(TEXT_SHORTCUTS)}</section></div>`;
  return openDialog({ key: "shortcuts", title: "Keyboard shortcuts", body, buttons: [{ label: "Close", kind: "primary" }] });
}

const search = () => import("./command_search.js");

/** Ctrl+F: the first search box of the page in view, or the search over everything when the page has none. */
function find(doc) {
  const host = visibleHost(doc);
  const box = host && [...host.querySelectorAll(".search input")].find((i) => !i.disabled && !i.closest("[hidden]") && i.offsetParent !== null);
  if (box) { box.focus(); box.select(); }
  else search().then((m) => m.openSearch());
}

/** Add the shortcut listener (once, at boot) and wire the Search button in the top line. While a dialog is open, the
 *  only active shortcut is Ctrl+K for closing the search. */
export function initShortcuts(win = window, doc = document) {
  win.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.repeat || e.isComposing) return;
    const hit = shortcutOf(e, !!(e.target && e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")));
    if (!hit) return;
    if (hit.id === "search") { e.preventDefault(); search().then((m) => m.toggleSearch()); return; }
    if (isOpen() || doc.querySelector("dialog[open]")) return;
    e.preventDefault();
    if (hit.id === "add") router.go("blocking", { tab: "add" });
    else if (hit.id === "page") router.go(PAGE_IDS[hit.n - 1]);
    else if (hit.id === "find") find(doc);
    else openShortcuts(doc);
  });
  const button = doc.getElementById("tb-search");
  if (button) button.addEventListener("click", () => search().then((m) => m.openSearch()));
}
