// Blocking > Overview: all blocked items in 1 list. Groups are 1 row (the members open under the arrow), followed by
// the loose items and the Disabled ones (also behind an arrow). Python (blocking_overview_get) computes the status,
// rules and order. This file filters, searches, opens and closes groups, and passes rows to overview_rows.js for
// painting.
// 1 virtual list (vlist) has all rows. A reload (a push, a draft change, every 30 s) reuses the nodes by key and
// writes only the changes. Countdowns ("Unlocked · 12m left") use the page's clock.
// Clicks: a group or the Disabled heading opens or closes, a member opens the member's own blockers, Edit calls
// js/pages/blocking.js, and Remove / Disable / Alerts use the draft (js/draft.js) with the challenge when needed.
// Exports: flatten, matchesFilter, hayOf, statusText, durationText, FILTERS, mount, load, patch, hide (and chipsHtml,
// statusParts, commonStatus from overview_rows.js). Styles: overview_style.js.
import { ld } from "../../bridge.js";
import { CANCELLED, parseNaive } from "../../challenge.js";
import { openDialog } from "../../dialog.js";
import { draftCall, FAILED } from "../../draft.js";
import { closeMenu, openMenu } from "../../menu.js";
import { empty, esc, ic, setText } from "../../ui.js";
import { createVList } from "../../vlist.js";
import { wireIconReady } from "../../appicon.js";
import { takeEarlyOverview } from "./early.js";
import { blockNow } from "./block_now.js";
import { addTimeItem } from "./add_time.js";
import { createBatch } from "./batch.js";
import { commonStatus, createRow, paintStatus, renderRow } from "./overview_rows.js";
import { STYLE } from "./overview_style.js";

export { chipsHtml, statusParts, commonStatus } from "./overview_rows.js";

export const freshMs = 10_000;
export const REFRESH_TICKS = 30;          // a reload every 30 s while shown (used times move)
export const SEARCH_MS = 120;

export const FILTERS = [["all", "All"], ["block", "Blocked now"], ["low", "Running low"], ["apps", "Apps & files"], ["sites", "Websites"], ["groups", "Groups"]];
const BLOCKED = new Set(["blocked", "pending"]);
const COUNTDOWN = { paused: "Paused \u00b7 ", unlocked: "Unlocked \u00b7 " };

// ---------------------------------------------------------------- plain helpers (tested in node)

/** rules.duration_text: "12m", "1h 05m", "2d 3h". */
export function durationText(seconds) {
  const minutes = Math.max(0, Math.floor(seconds / 60));
  const h = Math.floor(minutes / 60), m = minutes % 60, d = Math.floor(h / 24);
  if (d) return `${d}d ${h % 24}h`;
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

/** The status text, with the time left worked out for `nowMs` when it counts down ("Unlocked · 12m left"). */
export function statusText(status, nowMs) {
  const pre = COUNTDOWN[status.k];
  if (!pre || !status.until) return status.text;
  return `${pre}${durationText((parseNaive(status.until) - nowMs) / 1000)} left`;
}

const typeOf = (e) => e.type;
const isBlocked = (e) => BLOCKED.has(e.status.k);

/** Does this entry (an item or a group) pass the filter pill? */
export function matchesFilter(e, filter) {
  const members = e.t === "group" ? e.members : null;
  switch (filter) {
    case "block": return members ? members.some(isBlocked) : isBlocked(e);
    case "low": return members ? members.some((m) => m.low) || (!isBlocked(e) && e.chips.some((c) => c.k === "warn")) : !!e.low;
    case "apps": return members ? members.some((m) => typeOf(m) === "app" || typeOf(m) === "category") : typeOf(e) === "app" || typeOf(e) === "category";
    case "sites": return members ? members.some((m) => typeOf(m) === "site" || typeOf(m) === "category") : typeOf(e) === "site" || typeOf(e) === "category";
    case "groups": return e.t === "group";
    default: return true;
  }
}

/** Does this member of a group pass the search and the filter (a filter that looks inside groups)? */
function memberMatches(m, filter, query) {
  if (query && !`${m.name} ${(m.icon && m.icon.n) || ""}`.toLowerCase().includes(query)) return false;
  switch (filter) {
    case "block": return isBlocked(m);
    case "low": return !!m.low;
    case "apps": return typeOf(m) === "app" || typeOf(m) === "category";
    case "sites": return typeOf(m) === "site" || typeOf(m) === "category";
    default: return true;
  }
}

/** Lower-case text to search in: names, what it covers, the hosts / programs. A group also holds its members'. */
export function hayOf(e) {
  if (e._hay === undefined) {
    const own = [e.name, e.sub, e.icon && e.icon.n];
    for (const m of e.members || []) own.push(m.name, m.icon && m.icon.n);
    Object.defineProperty(e, "_hay", { value: own.filter(Boolean).join(" ").toLowerCase(), enumerable: false });
  }
  return e._hay;
}

/** The list rows for the entries from Python, the search, the filter and the groups opened or closed by hand (`open`,
 *  `shut`: ids, `disabledOpen`: the Disabled heading is open). An open group shows all members. During a search or a
 *  member filter, matching members are shown unless the group was closed by hand. `same` marks members with the
 *  group's most common status, shown without their own status. Keys are stable across reloads. */
export function flatten(entries, disabled, { q = "", filter = "all", open = new Set(), shut = new Set(), disabledOpen = true } = {}) {
  const query = q.trim().toLowerCase(), inside = !!query || ["block", "low", "apps", "sites"].includes(filter);
  const rows = [];
  for (const e of entries) {
    if (!matchesFilter(e, filter) || (query && !hayOf(e).includes(query))) continue;
    if (e.t === "item") { rows.push({ key: `i:${e.id}`, k: "item", e }); continue; }
    const found = inside && !shut.has(e.id) ? e.members.filter((m) => memberMatches(m, filter, query)) : [];
    const shown = open.has(e.id) ? e.members : found;
    rows.push({ key: `g:${e.id}`, k: "ghead", e, open: shown.length > 0 });
    const common = commonStatus(e.members);
    for (const m of shown) rows.push({ key: `m:${e.id}:${m.id}`, k: "member", e: m, g: e, same: m.status.text === common });
  }
  if (filter === "all") {
    const off = disabled.filter((d) => !query || `${d.name} ${(d.icon && d.icon.n) || ""}`.toLowerCase().includes(query));
    if (off.length) {
      const shownOff = disabledOpen || !!query;
      rows.push({ key: "dh", k: "dhead", n: off.length, open: shownOff });
      if (shownOff) for (const d of off) rows.push({ key: `d:${d.t}:${d.id}`, k: "drow", e: d });
    }
  }
  return rows;
}

// ---------------------------------------------------------------- state

let tab = null, root = null, list = null, vl = null;
let data = null, rows = [], query = "", filter = "all";
let clock = { base: 0, at: 0 };
let loadedRev;
let searchTimer = 0, ticks = 0, reloadQueued = false, expired = false;
const open = new Set(), shut = new Set();      // groups opened / closed by hand
let disabledOpen = true;                        // (the Disabled ones are listed until the heading is closed)
const els = {};
let batch = null;                // the picked rows and the bar in the list's heading (./batch.js)

const trustedNow = () => clock.base + (performance.now() - clock.at);
const q = (k) => root.querySelector(`[data-k="${k}"]`);
// a countdown shows Python's own words until a second has passed (the page's clock then takes over, see tick())
const statusNow = (status) => (performance.now() - clock.at < 1000 ? status.text : statusText(status, trustedNow()));

// ---------------------------------------------------------------- what a click does

/** Run a draft change; whatever comes of it (done, cancelled, refused), the list is read again. */
async function act(call, done) {
  const result = await call;
  if (result !== FAILED && result !== CANCELLED && done) done(result);
  tab.reload();
}

function removeRow(row) {
  if (!row) return;
  if (row.k === "item") act(draftCall("draft_remove_item", row.e.id), () => tab.confirm(`${row.e.name} removed`));
  else if (row.k === "ghead") act(draftCall("draft_remove_group", row.e.id), () => tab.confirm(`Group ${row.e.name} removed`));
}

function openRowMenu(btn, items) {
  btn.focus({ preventScroll: true });
  const close = () => btn.setAttribute("aria-expanded", "false");
  openMenu(btn, items.map((it) => it.onClick ? { ...it, onClick: () => { close(); it.onClick(); } } : it), { onClose: close });
  btn.setAttribute("aria-expanded", "true");
}

function chooseAlerts(btn, row) {
  const e = row.e;
  openRowMenu(btn, [{ heading: "Blocked-visit alerts" }, ...[[null, "Default"], ["on", "On"], ["off", "Off"]].map(([v, label]) => ({
    label, icon: "bell", checked: e.notify === v, onClick: () => { if (e.notify !== v) act(draftCall("draft_set_notify", e.id, v)); },
  }))]);
}

function editItemMenu(btn, e) {
  openRowMenu(btn, [{ label: "Edit its blockers", icon: "pencil", onClick: () => tab.editItem(e.id) },
    ...e.groups.map((g) => ({ label: `Edit group ${g.name}`, icon: "layers", onClick: () => tab.editGroup(g.id) }))]);
}

function rowMenu(btn, row) {
  if (row.k === "dhead") return;
  const e = row.e, group = row.k === "ghead" || e.t === "group";
  const edit = () => group ? tab.editGroup(e.id) : row.k === "item" && e.groups.length ? editItemMenu(btn, e) : tab.editItem(e.id);
  const items = [
    { label: "Edit", icon: "pencil", onClick: edit },
    { label: "Block now", icon: "ban", onClick: () => blockNow(e.id, group, () => tab.reload()) },
    addTimeItem(e, group, () => tab.reload()),
  ];
  const off = row.k !== "drow" && e.status?.k !== "disabled";
  items.push({ label: off ? "Disable" : "Enable", icon: off ? "pause" : "play",
    onClick: () => act(draftCall(group ? "draft_set_group_disabled" : "draft_set_disabled", e.id, off),
      () => tab.confirm(`${group ? "Group " : ""}${e.name} ${off ? "disabled" : "enabled"}`)) });
  if (row.k === "item") items.push({ label: "Blocked-visit alerts", icon: "bell", onClick: () => chooseAlerts(btn, row) });
  if (row.k === "item" || row.k === "ghead") items.push({ label: "Remove", icon: "trash", danger: true, onClick: () => {
    // Keep removal a two-step action, then use the same guarded draft call.
    openRowMenu(btn, [{ label: "Confirm", icon: "trash", danger: true, onClick: () => removeRow(row) }]);
  } });
  openRowMenu(btn, items);
}

/** Open or close a group's members (or the Disabled heading). */
function toggle(row) {
  if (row.k === "dhead") disabledOpen = !row.open;
  else if (row.open) { open.delete(row.e.id); shut.add(row.e.id); }
  else { open.add(row.e.id); shut.delete(row.e.id); }
  applyView(true);
}

function onClick(e) {
  const node = e.target.closest(".vl-row");
  if (!node || !node._row) return;
  const row = node._row, index = rows.indexOf(row);
  if (e.target.closest(".bo-pick")) { batch.pick(row, index, e.shiftKey); return; }
  const btn = e.target.closest("[data-act]");
  if (btn && btn.dataset.act === "more") { rowMenu(btn, row); return; }
  if (!btn && batch.click(e, row, index)) return;              // (Ctrl / Shift + click picks, a plain click clears the picks)
  if (row.k === "ghead" || row.k === "dhead") toggle(row);
  else if (row.k === "member") tab.editItem(row.e.id);
}

function onKey(e) {
  const node = e.target.closest && e.target.closest(".vl-row");
  if (!node || e.target !== node || !node._row || (e.key !== "Enter" && e.key !== " ")) return;
  const row = node._row;
  if (row.k === "ghead" || row.k === "dhead") { e.preventDefault(); toggle(row); }
  else if (row.k === "member") { e.preventDefault(); tab.editItem(row.e.id); }
}

// ---------------------------------------------------------------- the toolbar

const HELP = "Groups are 1 row, and the arrow shows the members. Members have a status only when different from the group. Choose a member to see the member's own blockers, or Edit to change the group. The tile before a rule shows the kind of blocker, and a red dot marks rules that are blocking now. The boxes, Ctrl and Shift select several rows to disable, enable, move to a group or remove together. Status shows the rules enforced now. \"Not applied\" marks changes waiting for Save changes.";

function openHelp() {
  openDialog({ key: "bo-help", title: "About this list", body: `<p>${esc(HELP)}</p>`, buttons: [{ label: "OK", kind: "primary" }] });
}

function openSort(btn) {
  openMenu(btn, data.sorts.map((s) => ({
    label: s, checked: s === data.sort,
    onClick: async () => {
      try { await ld.call("blocking_set_sort", s); } catch (_) { /* the list stays as it is */ }
      tab.reload();
    },
  })));
}

function setFilter(value) {
  filter = value;
  shut.clear();
  for (const b of root.querySelectorAll("[data-filter]")) b.setAttribute("aria-pressed", String(b.dataset.filter === value));
  applyView(false);
}

function onSearch() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { query = els.search.value; shut.clear(); applyView(false); }, SEARCH_MS);
}

function showEmergency() {
  import("../../emergency.js").then(({ openEmergency }) => openEmergency({ onDone: (r) => { tab.confirm(r.text, true); tab.reload(); } }));
}

// ---------------------------------------------------------------- showing the data

function applyView(keepScroll = true) {
  closeMenu();
  rows = flatten(data.entries, data.disabled, { q: query, filter, open, shut, disabledOpen });
  const none = data.counts.total === 0 && data.disabled.length === 0;
  els.empty.hidden = !none;
  els.card.hidden = none;
  els.nomatch.hidden = none || rows.length > 0;
  list.hidden = !rows.length;                     // (shown before the rows are set: the list needs its height to place them)
  els.toolbar.hidden = none;
  vl.setRows(rows, { keepScroll });
  batch.view(rows);
}

function render() {
  setText(els.title, `Everything blocked (${data.counts.total})`);
  setText(els.count, data.counts.total ? `${data.counts.blocked} blocked now` : "");
  setText(els.sort, data.sort);
  els.emergency.hidden = !data.emergency;
  applyView(true);
}

// ---------------------------------------------------------------- the tab contract

export function mount(host, t) {
  tab = t;
  root = host;
  host.classList.add("bk-fill");
  host.innerHTML = `${STYLE}<div class="bo">
    <div class="toolbar" data-k="toolbar">
      <div class="search">${ic("search")}<input class="input" placeholder="Search" aria-label="Search the list" data-k="search" autocomplete="off"></div>
      <div class="pills" role="group" aria-label="Filter">${FILTERS.map(([v, l]) => `<button class="pill" type="button" data-filter="${v}" aria-pressed="${v === "all"}">${l}</button>`).join("")}</div>
    </div>
    <div class="card list-card" data-k="card">
      <header class="card-h bo-h"><h3 data-k="title">Everything blocked</h3><button class="icon-btn icon-btn-sm" type="button" data-k="help" aria-label="About this list" title="About this list">${ic("info")}</button>
        <span class="grow"></span><span class="small muted" data-k="count"></span>
        <button class="btn btn-sm" type="button" data-k="sortbtn" aria-haspopup="menu">${ic("sort")}<span class="muted">Sort:</span><span data-k="sort">&nbsp;</span></button>
        <button class="btn btn-sm btn-emerg" type="button" data-k="emergency" hidden>${ic("lifebuoy")}Emergency unlock</button>
        <button class="btn btn-sm btn-primary" type="button" data-k="add">${ic("plus")}Add</button></header>
      <div class="bo-head bo-grid" data-k="head"><span class="bo-pick" role="checkbox" tabindex="0" aria-checked="false" aria-label="Select all" aria-keyshortcuts="Control+A" data-k="all">${ic("check")}</span><span></span><span></span><span class="cap">Item</span><span class="cap h-chips">Rules</span><span class="cap">Status</span><span></span></div>
      <div id="bo-list" data-k="list"></div>
      <div class="bo-empty" data-k="nomatch" hidden>${empty("k-grey", "search", "Nothing matches", "Try another word, or pick All.")}</div>
    </div>
    <div class="card bo-empty" data-k="empty" hidden>${empty("k-block", "ban", "Nothing blocked yet", "Use + Add to block a site, an app or a whole category.", `<button class="btn btn-primary" type="button" data-k="add2">${ic("plus")}Add</button>`)}</div>
  </div>`;
  for (const k of ["toolbar", "search", "count", "sort", "emergency", "title", "list", "nomatch", "empty", "card"]) els[k] = q(k);
  list = els.list;
  batch = createBatch({ host, list, head: q("head"), all: q("all"), reload: () => tab.reload(), done: (text) => { tab.confirm(text); tab.reload(); },
    groups: () => (data ? [...data.entries, ...data.disabled].filter((e) => e.t === "group") : []) });
  vl = createVList(list, { rowVar: "--row-h", measureRows: true, rows: [], key: (row) => row.key, create: createRow,
    render: (node, row) => { renderRow(node, row, statusNow); batch.mark(node); } });
  list.addEventListener("click", onClick);
  list.addEventListener("keydown", onKey);
  els.search.addEventListener("input", onSearch);
  host.querySelector(".pills").addEventListener("click", (e) => { const b = e.target.closest("[data-filter]"); if (b) setFilter(b.dataset.filter); });
  q("sortbtn").addEventListener("click", (e) => openSort(e.currentTarget));
  q("help").addEventListener("click", openHelp);
  q("add").addEventListener("click", () => tab.go("add"));
  q("add2").addEventListener("click", () => tab.go("add"));
  els.emergency.addEventListener("click", showEmergency);
  wireIconReady(ld.on, host);
  tab.every(tick);
}

export async function load() {
  const early = takeEarlyOverview();                                     // the first load uses the request early.js already sent
  loadedRev = early ? early.rev : ld.status.blocks ? ld.status.blocks.rev : undefined;       // (before the call: a push that comes meanwhile still reloads)
  data = await (early ? early.promise : ld.call("blocking_overview_get"));
  clock = { base: parseNaive(data.now), at: performance.now() };
  expired = false;
  render();
}

function tick() {
  if (!data) return;
  const now = trustedNow();
  for (const node of list.querySelectorAll(".vl-row:not([hidden])")) {
    const row = node._row;
    if (!row || !row.e || !row.e.status || row.same || row.k === "drow") continue;
    const s = row.e.status;
    if (!COUNTDOWN[s.k] || !s.until) continue;
    if (parseNaive(s.until) <= now) {
      if (!expired) { expired = true; tab.reload(); }              // it ran out: Python says what it is now
    } else paintStatus(node._refs, s, statusText(s, now));
  }
  if (++ticks % REFRESH_TICKS === 0) tab.reload();
}

function reloadSoon() {
  if (reloadQueued) return;
  reloadQueued = true;
  Promise.resolve().then(() => { reloadQueued = false; tab.reload(); });      // (pushes that arrive together reload once)
}

export function patch({ event, payload }) {
  if (event === "status") {
    // what the statuses depend on: any block changing (rev), the service starting / stopping, Pause my blocks
    if (payload && ((payload.blocks && payload.blocks.rev !== loadedRev) || "running" in payload || "pause" in payload)) reloadSoon();
    if (payload && payload.emergency && data) els.emergency.hidden = !payload.emergency.usable;      // switched on / off in Settings
  } else if (event === "draft") {
    if (!payload || payload.blocks !== false) reloadSoon();
  } else if (event === "blocks_changed") reloadSoon();
}

export function hide() {
  closeMenu();
  batch.clear();
  clearTimeout(searchTimer);
}
