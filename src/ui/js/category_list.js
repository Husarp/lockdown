// 1 category's apps and sites, opened from the legend entry (Dashboard > Today, Screen Time > Overview): rows with
// the time in the range and a category chip for moving (js/appmenu.js). Also the tooltips and roles of legend
// entries, and the "Manage categories" button of those cards (the category editor). Python decides when a move needs
// the Anti-Bypass challenge.
// Globals: none. Exports: legendTitle, listable, rowsOf, rangeWords, markLegend, wireCategoryLegend,
// manageCategoriesButton, openCategoryList.
import { iconImg, wireIconReady } from "./appicon.js";
import { ld } from "./bridge.js";
import { ensureCss, openCategoryEditor } from "./categories.js";
import { openDialog } from "./dialog.js";
import { el, esc, ic } from "./ui.js";

const KEY = "category-list";
const RANGE_WORDS = { Today: "today", Yesterday: "yesterday", "7 days": "in the last 7 days", "30 days": "in the last 30 days" };

// ---------------------------------------------------------------- plain helpers (node tests)

/** The tooltip of a legend entry: "Video: Streaming and video sites. ...", or the name for an entry with no meaning. */
export const legendTitle = (r) => (r.about ? `${r.name}: ${r.about}` : r.name);

/** Does this legend entry open a list? No activity has no apps or sites. */
export const listable = (key) => !!key && key !== "idle";

/** "today", "in the last 7 days" for a Screen Time range. */
export const rangeWords = (range) => RANGE_WORDS[range] || "today";

/** The rows of category `key` from Screen Time's Apps and Websites replies, longest first. */
export function rowsOf(key, apps, sites) {
  const pick = (reply, kind) => ((reply && reply.rows) || []).filter((r) => r.cat === key).map((r) => ({ ...r, kind }));
  return [...pick(apps, "app"), ...pick(sites, "site")].sort((a, b) => b.sec - a.sec || String(a.name).localeCompare(String(b.name)));
}

// ---------------------------------------------------------------- the legend

/** Write the changed key, words and tooltip of a legend node for wireCategoryLegend. An entry with a list is a
 *  button. */
export function markLegend(node, r) {
  const title = legendTitle(r);
  if (node.title !== title) node.title = title;
  const data = { cat: r.key, name: r.name, about: r.about || "", color: r.color || "" };
  for (const [k, v] of Object.entries(data)) if (node.dataset[k] !== v) node.dataset[k] = v;
  if (listable(r.key) && node.getAttribute("role") !== "button") {
    node.setAttribute("role", "button");
    node.tabIndex = 0;
    node.classList.add("lg-btn");
  }
}

/** A click, Enter or Space on a marked legend entry inside `host` opens its list for the range `range()` gives. */
export function wireCategoryLegend(host, range) {
  ensureCss();
  const open = (node) => {
    if (!listable(node.dataset.cat)) return;
    openCategoryList({ key: node.dataset.cat, name: node.dataset.name, about: node.dataset.about, color: node.dataset.color, range: range() });
  };
  host.addEventListener("click", (e) => {
    const node = e.target.closest("[data-cat]");
    if (node && host.contains(node)) open(node);
  });
  host.addEventListener("keydown", (e) => {
    const node = e.target.closest && e.target.closest("[data-cat]");
    if (node && host.contains(node) && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(node); }
  });
}

/** The "Manage categories" button of a card header: opens the category editor. */
export function manageCategoriesButton() {
  const b = el(`<button class="btn btn-sm" type="button" data-act="manage-cats">${ic("layers")}Manage categories…</button>`);
  b.addEventListener("click", () => openCategoryEditor());
  return b;
}

// ---------------------------------------------------------------- the list

function rowNode(r, reload) {
  const node = el(`<div class="cl-row" role="listitem"><span class="aic aic-sm">${iconImg(r.kind, r.key)}</span>` +
    `<span class="cl-name"><b></b><span class="small muted"></span></span><span class="num cl-time"></span>` +
    `<button type="button" class="cl-chip" aria-haspopup="menu"><span></span>${ic("chev-d")}</button></div>`);
  node.querySelector("b").textContent = r.name;
  node.querySelector(".cl-name .small").textContent = r.kind === "app" ? r.sub || "app" : "website";
  node.querySelector(".cl-time").textContent = r.time;
  const chip = node.querySelector(".cl-chip");
  chip.style.setProperty("--c", r.color);
  chip.firstElementChild.textContent = r.cat_name;
  chip.setAttribute("aria-label", `Category of ${r.name}: ${r.cat_name}`);
  chip.addEventListener("click", async () => {
    const { openAppMenu } = await import("./appmenu.js");
    openAppMenu(chip, { kind: r.kind, name: r.key, display: r.name, path: r.path || null }, { start: "category", onDone: reload });
  });
  return node;
}

/** The dialog for category {key, name, about, color} in `range` (Today / Yesterday / 7 days / 30 days). */
export function openCategoryList({ key, name, about = "", color = "", range = "Today" }) {
  ensureCss();
  const body = el(`<div class="cl"><p class="cl-about"><i class="cl-sw"></i><span></span></p>` +
    `<div class="cl-rows" role="list" aria-busy="true"></div><p class="cl-none" hidden></p><p class="cl-err" role="alert"></p></div>`);
  body.querySelector(".cl-sw").style.background = color;
  body.querySelector(".cl-about span").textContent = about || `Apps and sites in ${name}.`;
  const list = body.querySelector(".cl-rows"), none = body.querySelector(".cl-none"), err = body.querySelector(".cl-err");
  const h = openDialog({
    key: KEY, title: `${name} ${rangeWords(range)}`, body,
    buttons: [{ label: "Manage categories…", value: "manage" }, { label: "Done", kind: "primary" }],
  });
  if (!h) return null;
  const unhook = wireIconReady(ld.on, body);
  let seq = 0;
  async function reload() {
    const my = ++seq;
    err.textContent = "";
    try {
      const [apps, sites] = await Promise.all([ld.call("screentime_get", "apps", range), ld.call("screentime_get", "websites", range)]);
      if (my !== seq) return;
      const rows = rowsOf(key, apps, sites);
      list.replaceChildren(...rows.map((r) => rowNode(r, reload)));
      none.hidden = rows.length > 0;
      none.textContent = `Nothing in ${name} was used ${rangeWords(range)}.`;
    } catch (e) {
      err.textContent = (e && e.message) || "The list isn't available.";
    }
    list.removeAttribute("aria-busy");
  }
  reload();
  h.done.then((v) => {
    unhook();
    if (v === "manage") openCategoryEditor();
  });
  return h;
}
