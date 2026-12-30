// Groups tab Members box: the member list of the open group editor with the search, ticks, ways, extra limits and Add
// member. Enter in the search adds the top match (member_enter.js). groups.js calls mountMembers() once,
// resetMembers() for each opened group and stopMembersSearch() when hidden.
// Exports: SEARCH_MS, mountMembers, resetMembers, showMembers, stopMembersSearch.
import { openAppBrowser } from "../../appbrowser.js";
import { iconKey, iconUrl } from "../../appicon.js";
import { ld } from "../../bridge.js";
import { openCustomizeMember, openMemberWay } from "../../customize_member.js";
import { openMenu } from "../../menu.js";
import { moreOf, moreText } from "../../searchcap.js";
import { el, ic, setText, toast } from "../../ui.js";
import { createVList } from "../../vlist.js";
import { categorySub, duplicateOf, enterSiteOf, extrasLabel, memberOfItem, memberOfTarget, memberRows, siteSub, wayLabel }
  from "./group_rows.js";
import { onEnter, targetOfRow } from "./member_enter.js";
import { MAX_NEW, splitEntries } from "./site_entries.js";
import { openSitePaste } from "./site_paste.js";

export const SEARCH_MS = 120;
const VISIBLE_ROWS = 8;                    // the Members list shows this many rows, then scrolls

let page = null;                           // from groups.js: {els, editor: () => the open editor or null, rail, ways, now}
let els = null, vl = null;
let query = "", found = null, searchTimer = 0, seq = 0;

function createMemberRow() {
  const node = el(`<div class="row row-sm member-row ge-mrow" role="listitem">
    <label class="check"><input type="checkbox" data-act="tick"></label>
    <span class="aic ge-ic k-brand"><img alt="" decoding="async" draggable="false">${ic("folder", "ge-tile")}</span>
    <span class="name"><b class="ellip"></b><span class="ellip"></span></span>
    <span class="ge-end"><span class="hstack ge-acts"><button class="btn btn-sm" type="button" data-act="way" aria-haspopup="menu"></button><button class="btn btn-sm" type="button" data-act="extras"></button></span><span class="small faint ellip ge-sub"></span></span></div>`);
  node._r = { box: node.querySelector("input"), ic: node.querySelector(".ge-ic"), img: node.querySelector("img"), b: node.querySelector(".name b"),
    sub: node.querySelector(".name span"), acts: node.querySelector(".ge-acts"), way: node.querySelector('[data-act="way"]'),
    extras: node.querySelector('[data-act="extras"]'), end: node.querySelector(".ge-sub") };
  return node;
}

function setIcon(r, icon) {
  if (!icon || icon.k === "category") { r.ic.classList.add("tile"); return; }
  r.ic.classList.remove("tile");
  const key = iconKey(icon.k, icon.n);
  if (r.img.dataset.icon !== key) { r.img.dataset.icon = key; r.img.src = iconUrl(icon.k, icon.n); }
}

function renderMemberRow(node, row) {
  const r = node._r;
  const ed = page.editor();
  const members = ed ? ed.members : new Map();
  node._row = row;
  node.dataset.t = row.k;
  let name, sub, icon, on;
  if (row.k === "member") { ({ name, sub, icon } = row.m); on = true; node.dataset.key = row.m.key; }
  else if (row.k === "item") { ({ name, sub, icon } = row.item); node.dataset.key = `i:${row.item.id}`; on = members.has(node.dataset.key); }
  else if (row.k === "category") { name = row.cat.name; sub = categorySub(row.cat); icon = { k: "category", n: row.cat.key }; node.dataset.key = `n:category:${row.cat.key}`; on = members.has(node.dataset.key); }
  else if (row.k === "site") { name = row.site.name || row.site.host; sub = row.site.name ? siteSub(row.site) : "Add this website"; icon = { k: "site", n: row.site.host }; node.dataset.key = `n:site:${row.site.host}`; on = members.has(node.dataset.key); }
  else { name = row.app.name; sub = row.app.exe + (row.app.steam ? " · Steam" : ""); icon = { k: "app", n: row.app.exe }; node.dataset.key = `n:app:${row.app.exe}`; on = members.has(node.dataset.key); }
  r.box.checked = on;
  r.box.setAttribute("aria-label", `Member ${name}`);
  setText(r.b, name);
  setText(r.sub, sub);
  setIcon(r, icon);
  const controls = row.k === "member" && !query;
  r.acts.hidden = !controls;
  r.end.hidden = controls;
  if (controls) {
    const m = row.m;
    setText(r.way, wayLabel(m));
    r.way.setAttribute("aria-label", `Block method for ${m.name}: ${wayLabel(m)}`);
    setText(r.extras, extrasLabel(m));
    r.extras.classList.toggle("btn-primary", Object.keys(m.overrides || {}).length > 0);
    r.extras.setAttribute("aria-label", `Extra limits for ${m.name}`);
  } else {
    setText(r.end, row.k === "member" ? row.m.sub : "");
  }
}

/** Paint the Members box. `keep`: a small change of the same list (a tick, a way) with the same scroll position. */
export function showMembers(keep = false) {
  const ed = page.editor();
  const rows = memberRows(ed.members, query, found);
  const n = ed.members.size;
  setText(els.mcount, `${n} member${n === 1 ? "" : "s"}`);
  const none = !rows.length;
  els.mlist.hidden = none;
  els.mnone.hidden = !none;
  if (none) {
    els.mnone.textContent = query ? (found && found.loading ? "Loading apps…" : "No apps or sites match.") : "No members yet. Type to find apps and sites to add.";
  } else {
    els.mlist.style.height = `${Math.min(rows.length, VISIBLE_ROWS) * vl.rowHeight}px`;       // (the list needs a height to place its rows in)
  }
  const left = moreOf(found);                     // (matches the caps of Settings > Search left out)
  els.mhint.textContent = query ? (left ? moreText(left) : "All matches are shown. Choose the ones to add.") : "Only members are shown. Type to find more.";
  vl.setRows(rows, { keepScroll: keep });
}

async function runSearch() {
  searchTimer = 0;
  const text = els.search.value.trim();
  const my = ++seq;
  if (!text) { query = ""; found = null; if (page.editor()) showMembers(); return; }
  try {
    const r = await ld.call("group_member_search", text);
    if (my !== seq || !page.editor()) return;
    found = r;
  } catch (err) {
    if (my !== seq) return;
    found = { items: [], apps: [], site: null, sites: [], loading: false };
    toast((err && err.message) || "The search failed.");
  }
  query = text;
  showMembers();
}

const enterSite = () => enterSiteOf(found, els.search.value);

function onSearch() {
  clearTimeout(searchTimer);
  if (!els.search.value.trim()) { runSearch(); return; }           // back to the ticked members without a wait
  searchTimer = setTimeout(runSearch, SEARCH_MS);
}

function addMember(m) {
  const ed = page.editor();
  const dup = duplicateOf(ed.members, m.targets);
  if (dup || ed.members.has(m.key)) {
    toast(`${m.name} is already in this group.`);
    return false;
  }
  ed.members.set(m.key, m);
  return true;
}

function addTarget(t) {
  if (!page.editor()) return;
  addMember(memberOfTarget(t));
  showMembers(true);
}

/** List of websites on Add member, and a pasted list in the Members box: the recognized sites are added as new members. */
function pasteSites(text = "") {
  const ed = page.editor();
  if (!ed) return;
  const pending = [...ed.members.values()].filter((m) => m.id == null).length;
  openSitePaste(text, {
    has: (host) => !!duplicateOf(page.editor().members, [host, `www.${host}`]),
    room: Math.max(0, MAX_NEW - pending),
    onAdd: (hosts) => {
      for (const host of hosts) addMember(memberOfTarget({ kind: "site", name: host, display: host }));
      showMembers(true);
      toast(`${hosts.length} ${hosts.length === 1 ? "website" : "websites"} added`);
    },
  });
}

function onTick(node, box) {
  const row = node._row;
  const ed = page.editor();
  if (!row || !ed) return;
  if (row.k === "member") ed.members.delete(row.m.key);
  else if (!box.checked) {
    const key = node.dataset.key;
    ed.members.delete(key);
  } else if (row.k === "item") {
    if (!addMember(memberOfItem(row.item))) box.checked = false;
  } else if (!addMember(memberOfTarget(targetOfRow(row)))) box.checked = false;
  showMembers(true);
}

function groupWayFor(member) {
  return page.ways.value(member.kind === "site" ? "site" : "app");
}

function chooseWay(btn, member) {
  openMenu(btn, [
    { label: "Group's way", checked: !member.way, onClick: () => { member.way = null; showMembers(true); } },
    { label: "Its own way…", checked: !!member.way, onClick: () => openMemberWay({
      name: member.name, kind: member.kind, hosted: member.hosted, groupWay: groupWayFor(member), itemWay: member.itemWay, way: member.way,
      onDone: (way) => { member.way = way; showMembers(true); } }) },
  ]);
}

function customize(member) {
  const check = page.rail.check();
  const bad = check.errors.filter((e) => e.rule_type);
  if (bad.length) {                                      // the group's own rules must be fine first
    page.rail.showErrors(check.errors);
    els.err.textContent = "Fix the group's blockers first, then set a member's extra limits.";
    els.err.hidden = false;
    return;
  }
  els.err.hidden = true;
  openCustomizeMember({
    name: member.name, overrides: member.overrides || {}, groupRules: check.rules, now: page.now,
    onDone: (overrides) => { member.overrides = overrides; showMembers(true); },
  });
}

function onMembersClick(e) {
  const btn = e.target.closest("[data-act]");
  const node = e.target.closest(".vl-row");
  if (!btn || !node || !node._row || node._row.k !== "member") return;
  if (btn.dataset.act === "way") chooseWay(btn, node._row.m);
  else if (btn.dataset.act === "extras") customize(node._row.m);
}

const appTarget = (app) => ({ kind: "app", name: app.exe, display: app.name, path: app.path });

function addMenu(btn) {
  openMenu(btn, [
    { label: "App or program file…", icon: "app", onClick: () => openAppBrowser({ mode: "pick", onPick: (app) => addTarget(appTarget(app)),
      onPickMany: (apps) => apps.forEach((app) => addTarget(appTarget(app))) }) },
    { label: "Website…", icon: "globe", onClick: () => { els.search.focus(); els.mhint.textContent = "Type the website address, e.g. reddit.com, then press Enter."; } },
    { label: "List of websites…", icon: "globe", onClick: () => pasteSites() },
    { label: "Category…", icon: "folder", onClick: () => addCategory(btn) },
  ]);
}

/** "Category…": the chooser of the Add tab's picker (loaded on first use). The picked category becomes a new member. */
function addCategory(btn) {
  import("../../targetpicker.js")
    .then((m) => m.chooseCategory(btn, (c) => addTarget({ kind: "category", name: c.key, display: c.name }), toast))
    .catch(() => toast("The categories aren't available."));
}

/** Called once by groups.js mount(): the virtual list, the search box, Add member and the list's ticks and buttons. */
export function mountMembers(p) {
  page = p;
  els = p.els;
  vl = createVList(els.mlist, { rowVar: "--row-h-sm", rows: [], key: (row) => row.key, create: createMemberRow, render: renderMemberRow });
  els.mlist.setAttribute("role", "list");
  els.search.addEventListener("input", onSearch);
  els.search.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !page.editor()) return;
    e.preventDefault();
    onEnter({
      text: () => els.search.value.trim(),
      current: () => !searchTimer && found != null && query === els.search.value.trim(),
      refresh: () => { clearTimeout(searchTimer); return runSearch(); },
      site: enterSite,
      rows: () => memberRows(page.editor().members, query, found),
      addSite: (site) => addMember(memberOfTarget(site)),
      addRow: (row) => addMember(row.k === "item" ? memberOfItem(row.item) : memberOfTarget(targetOfRow(row))),
      clear: () => { els.search.value = ""; runSearch(); els.search.focus(); },
    });
  });
  els.search.addEventListener("paste", (e) => {             // pasting 2 or more addresses opens Add websites with them
    const text = e.clipboardData ? e.clipboardData.getData("text") : "";
    if (!page.editor() || splitEntries(text).length < 2) return;
    e.preventDefault();
    pasteSites(text);
  });
  els.add.addEventListener("click", (e) => addMenu(e.currentTarget));
  els.mlist.addEventListener("change", (e) => {
    const box = e.target.closest('[data-act="tick"]');
    const node = e.target.closest(".vl-row");
    if (box && node) onTick(node, box);
  });
  els.mlist.addEventListener("click", onMembersClick);
  ld.on("apps_ready", () => { if (page.editor() && query) runSearch(); });
}

/** Called by groups.js for each group it opens: the search box is emptied and a search answer still due is dropped. */
export function resetMembers() {
  query = "";
  found = null;
  els.search.value = "";
  seq++;
}

/** Called by groups.js hide(): a search still waiting for its timer is dropped. */
export function stopMembersSearch() {
  clearTimeout(searchTimer);
}
