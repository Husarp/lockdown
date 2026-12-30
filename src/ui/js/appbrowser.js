// The App browser dialog: every installed app and Steam game (and what is running right now), searchable.
//   openAppBrowser({mode: "browse" | "pick", onPick(app), onPickMany(apps), goBlocking, onDone})
//   browse  Screen Time: a list to look through; right-click an app for its menu (category, block it, add to a group ...)
//   pick    Add / Groups / Modes: clicking an app (or Enter) picks it - onPick({name, exe, path}) - and "Pick a program
//           file..." chooses any .exe / .jar / script / shortcut in Windows' Open dialog (checked in Python)
//           With onPickMany(apps) too (Groups), rows have a tick box (or Space) for several apps,
//           a click on a row adds to existing ticks, and "Add N apps" passes all of the apps in 1 call.
// The list is from the agent's cached catalog (Api `apps_list`: the best matches up to the App browser's cap of Settings >
// Search, 0 = all matches, and the total). A search is 1 small call, 120 ms after the last key. While the catalog is
// loading, the dialog shows a note, and the `apps_ready` push fills the list. Rows are a virtual list with the app icons.
import { ld } from "./bridge.js";
import { openDialog, closeDialog } from "./dialog.js";
import { createVList } from "./vlist.js";
import { iconUrl, iconKey, wireIconReady } from "./appicon.js";
import { openAppMenu } from "./appmenu.js";
import { ensureCss } from "./categories.js";
import { moreText } from "./searchcap.js";
import { el, ic, seg } from "./ui.js";

export const SEARCH_DELAY_MS = 120;
const KEY = "appbrowser";
const MANY = "pick-many";                    // the dialog result of "Add N apps"
const FILTERS = [["all", "All"], ["running", "Running"], ["games", "Games"]];
let saved = { query: "", filter: "all" };       // where the owner was, for when the dialog opens again after a challenge

/** The line above the list: "12 apps", or "1502 apps · 1442 more matches not shown. Typing narrows the list." with a
 *  cap of Settings > Search. `typed`: the search box has text. Plain, tested in node. */
export function countText(total, shown, loading, typed = false) {
  if (loading) return "Loading apps…";
  const n = `${total} app${total === 1 ? "" : "s"}`;
  return total > shown ? `${n} · ${moreText(total - shown, typed)}` : n;
}

/** The multi-pick confirm button: "Add 3 apps", or "Add apps" with none ticked. Plain, tested in node. */
export function addManyText(n) {
  return n > 0 ? `Add ${n} app${n === 1 ? "" : "s"}` : "Add apps";
}

/** One tick per program: by its full path when it has one, else by its exe name. */
export const tickKey = (app) => String(app.path || app.exe).toLowerCase();

export function openAppBrowser(opts = {}) {
  ensureCss();
  const many = opts.mode === "pick" && typeof opts.onPickMany === "function";
  const pick = opts.mode === "pick" && (typeof opts.onPick === "function" || many);
  const ticked = new Map(opts.ticked || []);       // multi-pick: tickKey -> {name, exe, path}
  const state = { ...saved };
  let seq = 0, timer = 0, closed = false, finished = false;
  let list = null, offIcons = null, offReady = null;

  const body = el(`<div class="ab ${pick ? "ab-pick" : "ab-browse"}${many ? " ab-many" : ""}">` +
    `<div class="ab-top"><label class="search">${ic("search")}<input class="input" type="search" placeholder="Search apps and games…" autocomplete="off" spellcheck="false" aria-label="Search apps"></label>` +
    (pick ? `<button class="btn" type="button" data-file>${ic("folder")}Pick a program file…</button>` : "") + `</div>` +
    `<div class="ab-line"><span class="ab-count muted small" role="status" aria-live="polite">Loading apps…</span><span class="grow"></span>${seg("abfilter", FILTERS, state.filter)}</div>` +
    `<div class="notice k-limit ab-warn" hidden>${ic("alert")}<div><div class="ab-warn-text"></div><div class="hstack"><button class="btn btn-sm btn-primary" type="button" data-yes></button><button class="btn btn-sm" type="button" data-no>Cancel</button></div></div></div>` +
    `<div style="position:relative"><div class="ab-list" role="listbox" aria-label="Apps"${many ? ' aria-multiselectable="true"' : ""}></div><div class="ab-empty" hidden></div></div>` +
    `<p class="small muted" style="margin:0">${many ? "Pick 1 or more apps · more options in the right-click menu" : pick ? "Pick an app · more options in the right-click menu" : "Category, block and group options are in the right-click menu"}</p>` +
    `<p class="small muted" style="margin:0">If a protected game cannot be closed, also pick its launcher to block future launches. An already-running protected game may stay open.</p></div>`);
  const input = body.querySelector("input.input"), count = body.querySelector(".ab-count"), empty = body.querySelector(".ab-empty");
  const warn = body.querySelector(".ab-warn");
  input.value = state.query;

  const setCount = (text, bad = false) => { count.textContent = text; count.classList.toggle("bad", bad); };

  // ---------------------------------------------------------------- rows
  function createRow() {
    const row = el(`<div class="row row-sm ab-row" role="option" tabindex="0">${many ? '<span class="check ab-check"><input type="checkbox" tabindex="-1" aria-hidden="true"></span>' : ""}<span class="aic"><img data-icon="" alt="" decoding="async" draggable="false"></span>` +
      `<span class="name"><b></b><span></span></span><span class="ab-run" hidden>RUNNING</span></div>`);
    row._img = row.querySelector("img");
    row._b = row.querySelector("b");
    row._sub = row.querySelector(".name span");
    row._run = row.querySelector(".ab-run");
    row._box = row.querySelector(".ab-check input");
    return row;
  }

  function renderRow(row, app) {
    row._app = app;
    if (row._b.textContent !== app.name) row._b.textContent = app.name;
    const sub = app.exe + (app.steam ? " · Steam" : app.launcher ? ` · ${app.launcher}` : "");
    if (row._sub.textContent !== sub) row._sub.textContent = sub;
    row._run.hidden = !app.running;
    if (row._box) {
      const on = ticked.has(tickKey(app));
      row._box.checked = on;
      row.setAttribute("aria-selected", String(on));
    }
    const key = iconKey("app", app.exe);
    if (row._img.dataset.icon !== key) {
      row._img.dataset.icon = key;
      row._img.src = iconUrl("app", app.exe);
    }
  }

  const picked = (app) => ({ name: app.name, exe: app.exe, path: app.path || null });

  function paintTicks() {
    if (list) list.refresh();
    const btn = h && h.el.querySelector(".dlg-f [data-primary]");
    if (btn) { btn.textContent = addManyText(ticked.size); btn.disabled = ticked.size === 0; }
  }

  const toggle = (app) => {
    const one = picked(app), k = tickKey(one);
    if (ticked.has(k)) ticked.delete(k); else ticked.set(k, one);
    paintTicks();
  };

  const choose = (app) => {
    if (!pick) return;
    if (many && ticked.size) { toggle(app); return; }     // (collecting ticks: a click adds this one too)
    closeDialog({ picked: picked(app) });
  };

  const takeFile = (app) => {
    if (!(many && ticked.size)) { choose(app); return; }
    ticked.set(tickKey(app), picked(app));
    warn.hidden = true;
    paintTicks();
  };

  const menuFor = (event, app) => {
    openAppMenu(event, { kind: "app", name: app.exe, display: app.name, path: app.path || null }, {
      notify: (text) => setCount(text),
      goBlocking: opts.goBlocking,
      onDone: opts.onDone,
      restore: () => { if (!finished) openAppBrowser(many ? { ...opts, ticked: [...ticked] } : opts); },
    });
  };

  // ---------------------------------------------------------------- the list
  async function run() {
    const my = ++seq;
    let r;
    try {
      r = await ld.call("apps_list", state.filter, state.query);
    } catch (err) {
      if (my === seq && !closed) setCount(err.message || "The app list isn't available.", true);
      return;
    }
    if (my !== seq || closed) return;
    if (r.loading) {                       // the catalog isn't ready: apps_ready runs this again
      list.setRows([]);
      empty.hidden = true;
      setCount(countText(0, 0, true));
      return;
    }
    list.setRows(r.apps);
    empty.textContent = "No apps found.";
    empty.hidden = r.apps.length > 0;
    setCount(countText(r.total, r.apps.length, false, !!state.query));
  }

  function later() {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = 0; state.query = input.value.trim(); saved.query = state.query; run(); }, SEARCH_DELAY_MS);
  }

  // ---------------------------------------------------------------- Pick a program file
  async function pickFile() {
    warn.hidden = true;
    let r;
    try { r = await ld.call("pick_program_file"); } catch (err) { setCount(err.message, true); return; }
    if (!r) return;
    const app = { name: r.name, exe: r.exe, path: r.path };
    if (!r.whole_interpreter) return takeFile(app);
    // java.exe / cmd.exe ... itself: blocking it blocks every program it runs - asked first
    body.querySelector(".ab-warn-text").textContent = `${r.exe} runs other programs too - blocking it blocks every one of them. To block one game or script, pick its own file (.jar, .py, .bat ...) or its shortcut.`;
    const yes = warn.querySelector("[data-yes]");
    yes.textContent = `Block all of ${r.exe}`;
    yes.onclick = () => takeFile(app);
    warn.hidden = false;
    yes.focus();
  }

  // ---------------------------------------------------------------- the dialog
  const h = openDialog({
    key: KEY, title: pick ? "Browse apps" : "Apps", wide: true, body,
    buttons: many
      ? [{ label: "Cancel", value: undefined }, { label: addManyText(ticked.size), kind: "primary", value: MANY, disabled: !ticked.size }]
      : [{ label: pick ? "Cancel" : "Close", value: undefined }],
    onClose: (result) => {
      if (result === "replaced") { cleanup(); return; }     // a challenge / prompt took it over: the menu opens it again
      finished = true;
      cleanup();
      if (result && result.picked) {
        if (opts.onPick) opts.onPick(result.picked);
        else if (many) opts.onPickMany([result.picked]);
      } else if (result === MANY && many && ticked.size) opts.onPickMany([...ticked.values()]);
    },
  });
  if (!h) return null;

  function cleanup() {
    closed = true;
    clearTimeout(timer);
    if (list) list.destroy();
    if (offIcons) offIcons();
    if (offReady) offReady();
  }

  list = createVList(body.querySelector(".ab-list"), {
    rowVar: "--row-h-sm", rows: [], create: createRow, render: renderRow,
  });
  offIcons = wireIconReady(ld.on, body);
  offReady = ld.on("apps_ready", () => { if (!closed) run(); });
  const listEl = body.querySelector(".ab-list");

  input.addEventListener("input", later);
  body.addEventListener("seg", (e) => {
    if (e.detail.name !== "abfilter") return;
    state.filter = e.detail.value;
    saved.filter = state.filter;
    run();
  });
  listEl.addEventListener("click", (e) => {
    const row = e.target.closest(".ab-row");
    if (!row || !row._app) return;
    if (many && e.target.closest(".ab-check")) toggle(row._app);
    else choose(row._app);
  });
  listEl.addEventListener("contextmenu", (e) => {
    const row = e.target.closest(".ab-row");
    if (!row || !row._app) return;
    e.preventDefault();
    menuFor(e, row._app);
  });
  listEl.addEventListener("keydown", (e) => {
    const row = e.target.closest && e.target.closest(".ab-row");
    if (!row || !row._app) return;
    if (e.key === " " && many) { e.preventDefault(); toggle(row._app); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(row._app); }
    else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) {
      e.preventDefault();
      const r = row.getBoundingClientRect();
      menuFor({ x: r.left + 24, y: r.bottom }, row._app);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const i = row._i + (e.key === "ArrowDown" ? 1 : -1);
      if (i < 0 || i >= list.rows.length) return;
      const find = () => [...listEl.querySelectorAll(".ab-row")].find((n) => !n.hidden && n._i === i);
      const n = find();
      if (n) n.focus();
      else { list.scrollToIndex(i); requestAnimationFrame(() => requestAnimationFrame(() => { const m = find(); if (m) m.focus(); })); }
    }
  });
  const file = body.querySelector("[data-file]");
  if (file) file.addEventListener("click", pickFile);
  warn.querySelector("[data-no]").addEventListener("click", () => { warn.hidden = true; input.focus(); });
  input.focus();
  run();
  return h;
}
