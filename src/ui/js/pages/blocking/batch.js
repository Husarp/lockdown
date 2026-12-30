// Batch actions of Blocking > Overview: row boxes, Ctrl + click and Shift + click pick rows, Select all picks all
// rows in view, and the bar in the list's heading disables, enables, moves to a group or removes the picked rows in 1
// draft call (draft_batch).
// Reason: Python saves the batch as 1 draft edit (webapi/blocking_batch.py) with 1 challenge while Anti-Bypass is
// locked.
// Exports: targetOf, selKey, rangeTargets, doneText, createBatch.
import { CANCELLED } from "../../challenge.js";
import { draftCall, FAILED } from "../../draft.js";
import { openMenu } from "../../menu.js";
import { el, ic, setText } from "../../ui.js";

/** {t, id, name} of a row that can be picked (an item, a member, a group, a disabled one), else null. */
export function targetOf(row) {
  if (!row || !row.e) return null;
  if (row.k === "item" || row.k === "member") return { t: "item", id: row.e.id, name: row.e.name };
  if (row.k === "ghead") return { t: "group", id: row.e.id, name: row.e.name };
  if (row.k === "drow") return { t: row.e.t === "group" ? "group" : "item", id: row.e.id, name: row.e.name };
  return null;
}

/** One key per item or group: an item that is a member of 2 groups has 2 rows and 1 key. */
export const selKey = (target) => `${target.t}:${target.id}`;

/** Every pickable row from index a to index b, both included, as key -> target. */
export function rangeTargets(rows, a, b) {
  const [lo, hi] = a <= b ? [a, b] : [b, a];
  const out = new Map();
  for (const row of rows.slice(Math.max(0, lo), hi + 1)) {
    const target = targetOf(row);
    if (target) out.set(selKey(target), target);
  }
  return out;
}

const DONE = { disable: "disabled", enable: "enabled", remove: "removed" };

/** Set (or with null remove) an attribute only when it differs. */
function attr(node, name, value) {
  if (node.getAttribute(name) === value) return;
  if (value === null) node.removeAttribute(name); else node.setAttribute(name, value);
}

/** The notice after a batch: "3 disabled", "2 moved to Fun". */
export function doneText(action, count, group) {
  return `${count} ${action === "move" ? `moved to ${group}` : DONE[action]}`;
}

// While rows are picked the heading shows the bar in place of its column names (no row moves when it opens).
const STYLE = `<style>
.bo-head .bo-batch { grid-column: 2 / -1; display: none; align-items: center; flex-wrap: wrap; gap: var(--sp-2); min-width: 0; }
.bo-head.picking { height: auto; min-height: calc(34px * var(--s)); }
.bo-head.picking .bo-batch { display: flex; }
.bo-head.picking > :not(.bo-pick):not(.bo-batch) { display: none; }
.bo-batch b { margin-right: var(--sp-2); font-weight: var(--fw-semibold); }
#bo-list .vl-row.sel, #bo-list .vl-row.sel:hover { background: var(--surface-3); }
</style>`;

const BAR_HTML = `<div class="bo-batch" role="toolbar" aria-label="Selected rows">${STYLE}
  <b data-b="count"></b>
  <button class="btn btn-sm" type="button" data-b="disable">${ic("pause")}Disable</button>
  <button class="btn btn-sm" type="button" data-b="enable">${ic("play")}Enable</button>
  <button class="btn btn-sm" type="button" data-b="move" aria-haspopup="menu">${ic("layers")}Move to group</button>
  <button class="btn btn-sm" type="button" data-b="remove" aria-haspopup="menu">${ic("trash")}Remove</button>
  <span class="grow"></span>
  <button class="icon-btn icon-btn-sm" type="button" data-b="clear" aria-label="Clear the selection" aria-keyshortcuts="Escape" title="Clear the selection">${ic("x")}</button>
</div>`;

/** The picks and the bar. host: the Overview pane. list: the virtual list's element. head: the list's heading with
 *  the bar. all: the Select all box. groups(): the groups to move into. done(text): called after a batch. reload():
 *  reads the list again. */
export function createBatch({ host, list, head, all, groups, done, reload }) {
  const bar = el(BAR_HTML);
  head.append(bar);
  const part = (k) => bar.querySelector(`[data-b="${k}"]`);
  const picked = new Map();
  let view = [], anchor = -1;

  /** Paint a row of the list: its pick box, its background and aria-selected (only what changed: it runs on every
   *  render of a row while the list scrolls). */
  function mark(node) {
    const target = targetOf(node._row);
    const on = !!target && picked.has(selKey(target));
    if (node.classList.contains("sel") !== on) node.classList.toggle("sel", on);
    attr(node, "aria-selected", target ? String(on) : null);
    const box = (node._refs && node._refs.pick) || node.querySelector(".bo-pick");
    if (box) {
      attr(box, "aria-checked", String(on));
      attr(box, "aria-label", target ? `Select ${target.name}` : "Select");
    }
  }

  function changed() {
    for (const node of list.querySelectorAll(".vl-row")) if (node._row) mark(node);
    head.classList.toggle("picking", picked.size > 0);
    setText(part("count"), `${picked.size} selected`);
    const groupPicked = [...picked.values()].some((t) => t.t === "group");
    const move = part("move"), none = !groups().length;
    move.disabled = groupPicked || none;
    move.title = groupPicked ? "Only items can go into a group" : none ? "There are no groups yet" : "";
    const keys = [...rangeTargets(view, 0, view.length - 1).keys()];
    const on = keys.filter((k) => picked.has(k)).length;
    all.setAttribute("aria-checked", keys.length > 0 && on === keys.length ? "true" : on > 0 ? "mixed" : "false");
  }

  function clear() {
    if (!picked.size) return;
    picked.clear();
    anchor = -1;
    changed();
  }

  /** A row's own box: picks or unpicks the row. With Shift, all rows from the last picked one. */
  function pick(row, index, shift = false) {
    const target = targetOf(row);
    if (!target) return;
    if (shift && anchor >= 0) {
      for (const [k, t] of rangeTargets(view, anchor, index)) picked.set(k, t);
    } else {
      const k = selKey(target);
      if (picked.has(k)) picked.delete(k); else picked.set(k, target);
      anchor = index;
    }
    changed();
  }

  /** A click on a row (outside the buttons and the box): true when a row was picked or unpicked. A plain click clears
   *  the picks and returns false for the row's normal click action. */
  function click(e, row, index) {
    const target = targetOf(row);
    if (!target || !(e.ctrlKey || e.metaKey || e.shiftKey)) {
      clear();
      return false;
    }
    if (e.shiftKey) {
      for (const [k, t] of rangeTargets(view, anchor >= 0 ? anchor : index, index)) picked.set(k, t);
      window.getSelection()?.removeAllRanges();
    } else {
      const k = selKey(target);
      if (picked.has(k)) picked.delete(k); else picked.set(k, target);
      anchor = index;
    }
    changed();
    return true;
  }

  function selectAll() {
    const every = rangeTargets(view, 0, view.length - 1);
    if (every.size && [...every.keys()].every((k) => picked.has(k))) picked.clear();
    else for (const [k, t] of every) picked.set(k, t);
    anchor = -1;
    changed();
  }

  /** The rows in view now (a reload, a filter, a search, a group opened): picks that are not among them are dropped. */
  function setView(rows) {
    view = rows;
    const keys = rangeTargets(rows, 0, rows.length - 1);
    for (const k of [...picked.keys()]) if (!keys.has(k)) picked.delete(k);
    if (anchor >= rows.length) anchor = -1;
    changed();
  }

  async function run(action, group) {
    const targets = [...picked.values()].map(({ t, id }) => ({ t, id }));
    if (!targets.length) return;
    const result = await draftCall("draft_batch", action, targets, group ? group.id : null);
    if (result === FAILED || result === CANCELLED) { reload(); return; }
    picked.clear();
    anchor = -1;
    changed();
    done(doneText(action, targets.length, group && group.name));
  }

  bar.addEventListener("click", (e) => {
    const b = e.target.closest("[data-b]");
    if (!b || b.disabled) return;
    const k = b.dataset.b;
    if (k === "clear") clear();
    else if (k === "disable" || k === "enable") run(k);
    else if (k === "move") openMenu(b, [{ heading: "Move to group" }, ...groups().map((g) => ({ label: g.name, icon: "layers", onClick: () => run("move", g) }))]);
    else if (k === "remove") openMenu(b, [{ label: "Confirm", icon: "trash", danger: true, onClick: () => run("remove") }]);
  });
  all.addEventListener("click", selectAll);
  all.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); selectAll(); } });
  document.addEventListener("keydown", (e) => {                 // (a click on a row leaves the focus on the page body)
    if (e.defaultPrevented || !host.isConnected || host.closest("[hidden]") || document.querySelector("dialog[open]")) return;
    if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
    if (e.key === "Escape" && picked.size) { e.preventDefault(); clear(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") { e.preventDefault(); selectAll(); }
  });

  return { mark, click, pick, clear, selectAll, view: setView, get size() { return picked.size; } };
}
