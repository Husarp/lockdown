// Blocking > Groups tab: the group cards on the left and the group editor (name, shared blockers, ways, members) on the
// right. Each edit is saved through the draft, and Python decides what needs the challenge.
// The card menu is in group_menu.js, copies in group_copy.js, the Members box in group_members.js, row helpers in
// group_rows.js and the CSS in group_style.js.
// Exports: freshMs, REFRESH_TICKS, load, mount, show, hide, patch.
import { wireIconReady } from "../../appicon.js";
import { ld } from "../../bridge.js";
import { CANCELLED, parseNaive } from "../../challenge.js";
import { createWays } from "../../ways.js";
import { draftCall, FAILED } from "../../draft.js";
import { openMenu } from "../../menu.js";
import { autoIcon, chipHtml, openLookPicker, paint } from "../../groupicons.js";
import { createRail } from "../../rules/rail.js";
import { blockNow, mergeBlockNow } from "./block_now.js";
import { copiedRules, copyOfGroup } from "./group_copy.js";
import { mountMembers, resetMembers, showMembers, stopMembersSearch } from "./group_members.js";
import { openCardMenu } from "./group_menu.js";
import { donePayload, membersLine } from "./group_rows.js";
import { STYLE } from "./group_style.js";
import * as S from "../../rules/summary.js";
import { confirmButton, el, empty, ic, setText, toast } from "../../ui.js";
import { chipsHtml } from "./overview.js";

export const freshMs = 10_000;
export const REFRESH_TICKS = 30;          // a reload every 30 s while shown (the statuses move with the clock)

const STATUS_CLASS = { unsaved: "chip-low", disabled: "chip-paused", allowed: "chip-ok", pending: "chip-low", blocked: "chip-block", empty: "chip-paused" };

// ---------------------------------------------------------------- state

let tab = null, root = null;
let cards = [];                      // groups_list
let loaded = false, wantEdit = null, ticks = 0, reloadQueued = false;
let clock = { base: 0, at: 0 };
let ed = null;                       // the open editor: {id, isNew, disabled, members: Map, busy, look: {icon, color} picked (null = automatic), autoColor}
let rail = null, ways = null;
const nodes = new Map();             // group id -> its card
const els = {};

const trustedNow = () => clock.base + (performance.now() - clock.at);
const q = (k) => root.querySelector(`[data-k="g-${k}"]`);

// ---------------------------------------------------------------- the list

function createCard() {
  const node = el(`<div class="card card-click group-card gp-card" role="button" tabindex="0">
    <div class="top">${chipHtml({ icon: "folder", color: "orange" }, "gp-ic")}<div class="grow"><h3 class="ellip"></h3><span class="small muted ellip"></span></div>
    <span class="chip"><span></span></span></div>
    <div class="gp-chips"></div><div class="small muted gp-ways"></div>
    <button class="icon-btn icon-btn-sm gp-more" type="button" data-act="more" aria-label="More options" title="More options" aria-haspopup="menu" aria-expanded="false">${ic("more")}</button></div>`);
  node._r = { ic: node.querySelector(".gp-ic"), name: node.querySelector("h3"), line: node.querySelector(".grow .small"), chip: node.querySelector(".chip"), chipText: node.querySelector(".chip span"),
    chips: node.querySelector(".gp-chips"), ways: node.querySelector(".gp-ways"), more: node.querySelector(".gp-more") };
  return node;
}

function paintCard(node, g) {
  const r = node._r;
  node.dataset.id = g.id;
  paint(r.ic, g);
  setText(r.name, g.name);
  setText(r.line, membersLine(g));
  r.line.title = r.line.textContent;
  const className = `chip ${STATUS_CLASS[g.status.k] || "chip-paused"}`;
  if (r.chip.className !== className) r.chip.className = className;
  setText(r.chipText, g.status.text);
  r.chip.title = g.status.title || g.status.text;
  const sig = JSON.stringify(g.chips);
  if (node._sig !== sig) { node._sig = sig; r.chips.innerHTML = chipsHtml(g.chips); r.chips.title = g.chips.map((c) => c.t).join("\n"); }
  setText(r.ways, g.ways);
  node.setAttribute("aria-current", String(!!ed && ed.id === g.id));
  node.setAttribute("aria-label", `${g.name}, ${g.status.text}`);
}

function renderList() {
  const present = new Set(cards.map((g) => g.id));
  for (const [id, node] of nodes) if (!present.has(id)) { node.remove(); nodes.delete(id); }
  const order = [];
  for (const g of cards) {
    let node = nodes.get(g.id);
    if (!node) { node = createCard(); nodes.set(g.id, node); }
    paintCard(node, g);
    order.push(node);
  }
  const current = [...els.cards.children];
  if (order.length !== current.length || order.some((n, i) => n !== current[i])) els.cards.replaceChildren(...order);
  els.none.hidden = cards.length > 0;
}

function markSelected() {
  for (const [id, node] of nodes) node.setAttribute("aria-current", String(!!ed && ed.id === id));
}

/** A card's menu (group_menu.js) with its group's actions, at `at`. Pressing Esc puts the focus back on `from`. */
function cardMenu(card, from, at = card._r.more) {
  const id = Number(card.dataset.id), g = cards.find((c) => c.id === id);
  if (!g) return;
  openCardMenu(card._r.more, from, at, {
    edit: () => openEditor(id), duplicate: () => openCopy(id, true), duplicateRules: () => openCopy(id, false),
    blockNow: () => blockGroup(id), remove: () => removeGroup(id, g.name),
  });
}

export async function load() {
  const data = await ld.call("groups_list");
  clock = { base: parseNaive(data.now), at: performance.now() };
  cards = data.groups;
  loaded = true;
  renderList();
  openWanted();
}

function openWanted() {
  if (wantEdit == null) return;
  const id = wantEdit;
  wantEdit = null;
  openEditor(id === "new" ? null : id);
}

function reloadSoon() {
  if (reloadQueued) return;
  reloadQueued = true;
  Promise.resolve().then(() => { reloadQueued = false; tab.reload(); });
}

function tick() {
  if (++ticks % REFRESH_TICKS === 0) tab.reload();
}

// ---------------------------------------------------------------- the editor

const nameValue = () => els.name.value.replace(/\s+/g, " ").trim();

function showEditor(on) {
  els.editor.hidden = !on;
  els.blank.hidden = on;
}

/** group_get, or null after a toast for a removed group. */
async function fetchGroup(id) {
  try {
    return await ld.call("group_get", id);
  } catch (err) {
    toast((err && err.message) || "That group isn't there any more.");
    tab.reload();
    return null;
  }
}

async function openEditor(id) {
  const g = await fetchGroup(id);
  if (g) fillEditor(g);
}

/** Duplicate / Duplicate rules only: the editor as a new, unsaved group filled from group `id`. */
async function openCopy(id, withMembers) {
  const [src, fresh] = await Promise.all([fetchGroup(id), fetchGroup(null)]);
  if (!src || !fresh) return;
  const { g, dropped } = copyOfGroup(src, fresh, cards.map((c) => c.name), withMembers);
  fillEditor(g);
  els.name.select();
  if (dropped) toast("Temporary blocks that already started aren't copied.");
}

function fillEditor(g) {
  clock = { base: parseNaive(g.now), at: performance.now() };
  ed = { id: g.id, isNew: !!g.new, disabled: !!g.disabled, members: new Map(), busy: false,
    look: { icon: g.icon_picked ? g.icon : null, color: g.color_picked ? g.color : null }, autoColor: g.auto_color };
  setText(els.title, g.new ? "New group" : "Edit group");
  els.name.value = g.name;
  paintLook();
  clearErrors();
  els.remove.hidden = els.disable.hidden = g.new;
  q("block-now").hidden = g.new;
  q("copyrow").hidden = !cards.some((c) => c.id !== g.id);
  setText(els.disable, g.disabled ? "Enable" : "Disable");
  rail.load(g.rules);
  setText(q("extra-today"), g.extra_today || "");
  q("extra-today").hidden = !g.extra_today;
  ways.set("app", g.ways.app);
  ways.set("site", g.ways.site);
  noteWays();
  for (const m of g.members) {
    ed.members.set(`i:${m.id}`, { key: `i:${m.id}`, id: m.id, name: m.name, kind: m.kind, type: m.type, icon: m.icon, sub: m.sub,
      targets: m.targets || [], hosted: !!m.hosted, itemWay: m.item_way || null, way: m.way || null, overrides: m.overrides || {}, target: null });
  }
  resetMembers();
  showEditor(true);
  showMembers();
  markSelected();
  if (g.new) els.name.focus();
  els.editor.scrollIntoView({ block: "nearest" });
}

/** Copy rules from: a menu of the other groups. The picked group fills the editor's blockers and ways. */
function copyRulesMenu(btn) {
  const others = cards.filter((c) => !ed || c.id !== ed.id);
  btn.setAttribute("aria-expanded", "true");
  openMenu(btn, [{ heading: "Copy rules from" }, ...others.map((c) => ({ label: c.name, onClick: () => copyRulesFrom(c.id) }))],
    { onClose: () => btn.setAttribute("aria-expanded", "false") });
}

async function copyRulesFrom(id) {
  const mine = ed;
  q("copy").setAttribute("aria-expanded", "false");
  const src = await fetchGroup(id);
  if (!src || !ed || ed !== mine) return;
  const { rules, dropped } = copiedRules(src);
  rail.load(rules);
  ways.set("app", src.ways.app);
  ways.set("site", src.ways.site);
  noteWays();
  clearErrors();
  toast(`Rules copied from ${src.name}.${dropped ? " Temporary blocks that already started aren't copied." : ""}`);
}

function closeEditor() {
  ed = null;
  showEditor(false);
  markSelected();
}

/** The chip in the editor's header: the picked icon / colour, else what the name and the group's number suggest. */
function paintLook() {
  paint(els.look, ed ? { icon: ed.look.icon || autoIcon(nameValue()), color: ed.look.color || ed.autoColor } : { icon: "folder", color: "orange" });
}

function pickLook() {
  if (!ed) return;
  openLookPicker({ look: ed.look, name: nameValue, autoColor: ed.autoColor, onChange: (look) => { if (ed) { ed.look = look; paintLook(); } } });
}

function clearErrors() {
  for (const k of ["err", "nameerr"]) { els[k].hidden = true; els[k].textContent = ""; }
  rail.showErrors([]);
}

function noteWays() {
  const unset = [];
  if (!ways.value("app")) unset.push("apps");
  if (!ways.value("site")) unset.push("sites");
  setText(els.wnote, unset.length ? `Nothing ticked for ${unset.join(" and ")}: each is blocked the way it was set when it was added.` : "");
}

function showErrors(errors) {
  clearErrors();
  const forRail = errors.filter((e) => e.field !== "name" && !e.member && e.field !== "members");
  const name = errors.find((e) => e.field === "name");
  const others = errors.filter((e) => e.member || e.field === "members");
  if (name) { els.nameerr.textContent = name.message; els.nameerr.hidden = false; els.name.focus(); }
  if (forRail.length) rail.showErrors(forRail);
  if (others.length) { els.err.textContent = others.map((e) => (e.member && e.field !== "members" ? `${e.member}: ${e.message}` : e.message)).join(" "); els.err.hidden = false; }
}

/** Done: check what can be checked here (instantly), then Python reads it all again. */
async function done() {
  if (!ed || ed.busy) return;
  clearErrors();
  const name = nameValue();
  const local = [];
  if (!name) local.push({ rule_type: null, field: "name", message: "Give the group a name." });
  local.push(...rail.check().errors);
  if (local.length) { showErrors(local); return; }
  ed.busy = true;
  els.done.disabled = true;
  const { id, isNew } = ed;
  try {
    const { members, pending } = donePayload(ed.members);
    const r = await draftCall("draft_set_group", id, name, rail.forms(), members, { app_block: ways.value("app"), site_block: ways.value("site") }, pending,
      { icon: ed.look.icon, color: ed.look.color });
    if (r === FAILED || r === CANCELLED) return;                  // a toast said why / the challenge was cancelled: the editor stays
    if (r && r.result && r.result.saved === false) { showErrors(r.result.errors || []); return; }
    closeEditor();
    tab.confirm(`Group ${name} ${isNew ? "added" : "saved"}`);
  } finally {
    if (ed) { ed.busy = false; els.done.disabled = false; } else els.done.disabled = false;
    tab.reload();
  }
}

/** The editor's Remove group and Remove on a card's menu: one guarded draft call, the challenge included. */
async function removeGroup(id, name) {
  const r = await draftCall("draft_remove_group", id);
  if (r !== FAILED && r !== CANCELLED) {
    if (ed && ed.id === id) closeEditor();
    tab.confirm(`Group ${name} removed`);
  }
  tab.reload();
}

function removeOpenGroup() {
  if (ed && !ed.isNew) removeGroup(ed.id, nameValue() || "the group");
}

async function toggleDisabled() {
  if (!ed || ed.isNew) return;
  const { id, disabled } = ed, name = nameValue() || "the group";
  const r = await draftCall("draft_set_group_disabled", id, !disabled);
  if (r !== FAILED && r !== CANCELLED) { closeEditor(); tab.confirm(`Group ${name} ${disabled ? "enabled" : "disabled"}`); }
  tab.reload();
}

/** Block now for group `id`, from the editor's button and a card's menu. An open editor of that group shows the block
 *  in its rail. */
function blockGroup(id) {
  blockNow(id, true, (r) => {
    if (ed && ed.id === id) mergeBlockNow(rail, r.until, trustedNow());
    tab.reload();
  });
}

// ---------------------------------------------------------------- the tab contract

export function mount(host, t) {
  tab = t;
  root = host;
  host.innerHTML = `${STYLE}<div class="gp">
    <p class="small muted gp-intro">A group shares its rules with all members, e.g. "Night schedule" blocks its apps and sites at night; "Games" gives all games 2 h a day together.</p>
    <div class="gp-list">
      <div class="gp-cards" data-k="g-cards" style="display:grid;gap:var(--sp-3)"></div>
      <div class="gp-none" data-k="g-none" hidden>${empty("k-sched", "layers", "No groups yet.", "A group shares one set of rules - for example one daily limit for all your games.")}</div>
      <button class="card card-click group-card gp-card gp-new" type="button" data-k="g-new">${ic("plus", "ic-lg")}<b>New group</b></button>
    </div>
    <div class="gp-right">
      <div class="card gp-blank" data-k="g-blank">${ic("layers", "ic-lg")}<h3>No group open</h3><p>Pick a group on the left to edit its rules and members, or make a new one.</p><button class="btn" type="button" data-k="g-new2">${ic("plus")}New group</button></div>
      <section class="ge" data-k="g-editor" hidden aria-label="Group editor">
        <div class="card ge-top"><header class="card-h"><button class="kic gp-look hue-orange" type="button" data-k="g-look" aria-haspopup="dialog" aria-label="Group icon and colour" title="Choose the icon and colour">${ic("folder")}</button><h2 data-k="g-title">New group</h2><span class="grow"></span>
          <span data-k="g-removeslot"></span>
          <button class="btn" type="button" data-k="g-block-now">Block now</button>
          <button class="btn" type="button" data-k="g-disable">Disable</button>
          <button class="btn" type="button" data-k="g-cancel">Cancel</button>
          <button class="btn btn-primary" type="button" data-k="g-done">Done</button></header>
          <div class="card-b ge-name"><label class="rule-lbl" for="ge-name">Name</label><input class="input" id="ge-name" data-k="g-name" placeholder="e.g. Night schedule, Games" autocomplete="off" maxlength="100"><p class="rule-err ge-nameerr" data-k="g-nameerr" role="alert" hidden></p></div></div>
        <p class="small" data-k="g-extra-today" hidden></p>
        <div class="ge-copy" data-k="g-copyrow" hidden><button class="btn btn-sm" type="button" data-k="g-copy" aria-haspopup="menu" aria-expanded="false">${ic("copy")}Copy rules from</button></div>
        <div data-k="g-rail"></div>
        <section class="card"><header class="card-h"><h3>How members are blocked</h3></header><div class="card-b">
          <div class="ge-wcols"><div><h4>Apps</h4><div data-k="g-wapp"></div></div><div><h4>Sites</h4><div data-k="g-wsite"></div></div></div>
          <p class="small muted ge-wnote" data-k="g-wnote"></p></div></section>
        <section class="card"><header class="card-h"><h3>Members</h3><span class="small muted" data-k="g-mcount"></span>
          <button class="btn btn-sm" type="button" data-k="g-add" aria-haspopup="menu">${ic("plus")}Add member</button></header>
          <div class="card-b" style="padding-bottom:var(--sp-2)"><div class="search">${ic("search")}<input class="input" data-k="g-search" placeholder="Type to find apps and sites to add" autocomplete="off" spellcheck="false" aria-label="Find members"></div>
            <p class="small faint" data-k="g-mhint" style="margin:var(--sp-2) 0 0"></p></div>
          <div class="ge-mlist"><div data-k="g-mlist" role="list" aria-label="Members"></div><p class="muted small ge-none" data-k="g-mnone" hidden></p></div></section>
        <p class="rule-err ge-err" data-k="g-err" role="alert" hidden></p>
      </section>
    </div></div>`;
  for (const k of ["cards", "none", "new", "new2", "blank", "editor", "title", "disable", "cancel", "done", "name", "nameerr", "wnote", "mcount", "search", "mhint",
    "mlist", "mnone", "err", "add", "look"]) els[k] = q(k);
  els.remove = confirmButton({ label: "Remove group", confirmLabel: "Confirm remove", cls: "btn", ms: 4000, onConfirm: removeOpenGroup });
  q("removeslot").replaceWith(els.remove);
  rail = createRail({ shared: true, types: S.RULE_TYPES, name: () => nameValue(), now: trustedNow, requireOne: true, compact: true });
  q("rail").replaceWith(rail.el);
  ways = createWays({ groups: ["app", "site"], compact: true, onChange: noteWays });
  q("wapp").append(ways.section("app"));
  q("wsite").append(ways.section("site"));
  mountMembers({ els, editor: () => ed, rail, ways, now: trustedNow });

  const newGroup = () => openEditor(null);
  els.new.addEventListener("click", newGroup);
  els.new2.addEventListener("click", newGroup);
  els.cards.addEventListener("click", (e) => {
    const n = e.target.closest(".gp-card");
    if (!n) return;
    const more = e.target.closest('[data-act="more"]');
    if (more) cardMenu(n, more);
    else openEditor(Number(n.dataset.id));
  });
  els.cards.addEventListener("contextmenu", (e) => {
    const n = e.target.closest(".gp-card");
    if (!n) return;
    e.preventDefault();
    cardMenu(n, n, e);
  });
  els.cards.addEventListener("keydown", (e) => {
    const n = e.target.closest && e.target.closest(".gp-card");
    if (!n || e.target !== n) return;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openEditor(Number(n.dataset.id)); }
    else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) { e.preventDefault(); cardMenu(n, n); }
  });
  els.cancel.addEventListener("click", closeEditor);
  els.done.addEventListener("click", done);
  els.disable.addEventListener("click", toggleDisabled);
  q("block-now").addEventListener("click", () => blockGroup(ed.id));
  els.name.addEventListener("input", () => { els.nameerr.hidden = true; rail.refresh(); paintLook(); });
  els.look.addEventListener("click", pickLook);
  q("copy").addEventListener("click", (e) => copyRulesMenu(e.currentTarget));
  els.name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); done(); } });
  wireIconReady(ld.on, host);
  tab.every(tick);
}

/** `opts.edit`: a group id (or "new") to open - Overview's Edit, other pages' entry points. */
export function show(opts) {
  if (opts && opts.edit != null) {
    wantEdit = opts.edit;
    if (loaded) openWanted();
  }
}

export function hide() {
  stopMembersSearch();
}

export function patch({ event, payload }) {
  if (event === "status") {
    if (payload && (payload.blocks || "running" in payload || "pause" in payload)) reloadSoon();
  } else if (event === "draft") {
    if (!payload || payload.blocks !== false) reloadSoon();
  } else if (event === "blocks_changed") reloadSoon();
}
