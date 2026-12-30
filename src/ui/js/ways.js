// "When blocked": how a blocked app, program file, category or website is dealt with (blocker/apps.py, blocker/site_block.py).
//   apps and categories   Close app (not with Minimize)  - Also close its background processes (only with Close)  - Minimize
//                         - Grey it (the app stays open, the screen goes grey while it is in front: goes with neither
//                         Close nor Minimize, they cover it)  - Block internet. Default Close; a Steam game: Close + its
//                         background processes.
//   program files         Close app / Minimize only (a Java game or script runs inside javaw / python / cmd, which other
//                         programs use too: no internet cut, no background processes).
//   websites              Can't load it  - Close the tab (not with Go back)  - Go back  - Minimize. Default: Can't load it.
// The pure rules are exported (tested in node); createWays() draws the checkboxes. Python re-checks every choice
// (webapi/blocking_edit.py) - nothing here is trusted.
import { el, esc, ic } from "./ui.js";

const GREY_HELP = "The app is still open, and the whole screen is gray while the app is in front. Windows has separate Color filters under Settings > Accessibility. Lockdown's gray does not change the Windows filters.";
export const APP_WAYS = [
  ["close", "Close app", "The app has 10 s to save and close, then is force-closed. Apps started while blocked are closed without the wait."],
  ["background", "Also close its background processes", "Once the app is closed: what it started and what runs from its install folder."],
  ["minimize", "Minimize", "Keeps it running (e.g. a browser with many tabs) but minimizes it whenever it's opened."],
  ["grey", "Gray it", GREY_HELP],
  ["internet", "Block internet", "It can't connect to the internet."],
];
const wayOf = (flag) => APP_WAYS.find((w) => w[0] === flag);
export const FILE_WAYS = [wayOf("close"), wayOf("minimize")];
export const SITE_WAYS = [
  ["dns", "Can't load it", "The address can't load in any browser."],
  ["close", "Close the tab", "If you open it anyway, the tab is closed (a browser with one tab gets a fresh tab first)."],
  ["back", "Go back", "The browser goes back instead; if that doesn't leave the page, the tab is closed."],
  ["minimize", "Minimize", "Minimizes any browser window showing the blocked site in its selected tab, even behind another window. Close the tab and Go back take priority in the foreground."],
];
export const HOSTED_NOTE = "Java games and scripts run inside javaw.exe, python, cmd or PowerShell. Lockdown closes or minimizes only programs with this file name, in any folder. A renamed copy is not found. Block internet is not available here and would apply to all Java or Python programs.";

/** The groups of ways: app, category (its apps), file (a program file), site. */
export const GROUPS = ["app", "category", "file", "site"];
const LISTS = { app: APP_WAYS, category: APP_WAYS, file: FILE_WAYS, site: SITE_WAYS };
const TITLES = { app: "Apps", category: "Category (its apps)", file: "Program files", site: "Websites" };
const HINTS = {
  app: "Choose 1 or more. Close, Minimize and Gray it can't be combined.",
  category: "For all apps in the category. Close, Minimize and Gray it can't be combined.",
  file: "Close or Minimize. The file is found by name.",
  site: "Tick one or more; Close the tab and Go back exclude each other.",
};

/** A category of the built-in site list ("list:news", site_categories.py): its sites are blocked the way a site is. */
export const isListCategory = (t) => t.kind === "category" && String(t.target || "").startsWith("list:");

/** Which group a target belongs to: {kind: site | app | category, file: a program file (.jar, .bat ...)}. */
export const groupOf = (t) => (t.kind === "site" || isListCategory(t) ? "site" : t.kind === "category" ? "category" : t.file ? "file" : "app");

/** What a freshly picked target starts with. */
export function defaultWays(group, steam = false) {
  if (group === "site") return ["dns"];
  return steam && group === "app" ? ["close", "background"] : ["close"];
}

/** The ways after the owner ticked / unticked `flag`: Close and Minimize (and Close the tab and Go back) exclude each other,
 *  Grey it excludes Close and Minimize too (they cover it), the background processes go with Close. Returns a new array in
 *  list order. */
export function toggleWay(group, flags, flag, on) {
  const set = new Set(flags);
  if (!LISTS[group].some((w) => w[0] === flag)) return LISTS[group].map((w) => w[0]).filter((f) => set.has(f));
  if (on) {
    set.add(flag);
    if (group === "site") { if (flag === "close") set.delete("back"); else if (flag === "back") set.delete("close"); }
    else if (flag === "close") { set.delete("minimize"); set.delete("grey"); }
    else if (flag === "minimize") { set.delete("close"); set.delete("background"); set.delete("grey"); }
    else if (flag === "grey") { set.delete("close"); set.delete("background"); set.delete("minimize"); }
    else if (flag === "background" && !set.has("close")) set.delete("background");
  } else {
    set.delete(flag);
    if (flag === "close") set.delete("background");
  }
  return LISTS[group].map((w) => w[0]).filter((f) => set.has(f));
}

/** Can this box be ticked now? (the background processes need Close app) */
export const enabled = (group, flags, flag) => flag !== "background" || flags.includes("close");

/** Why nothing can be saved, or "" - the same words as Python's. */
export function waysProblem(group, flags) {
  if (group === "site") return flags.length ? "" : "Tick at least one of Can't load it / Close the tab / Go back / Minimize.";
  if (group === "file") return flags.some((f) => f === "close" || f === "minimize") ? "" : "Tick Close app or Minimize.";
  return flags.some((f) => f !== "background") ? "" : "Choose at least 1 of Close app, Minimize, Gray it and Block internet.";
}

// ---------------------------------------------------------------- the boxes

/** Words for a way, "Close app + its background processes" / "Can't load + Close the tab". Pure. */
export function wayText(kind, way) {
  const flags = new Set(String(way || "").split(",").filter(Boolean));
  const list = kind === "site" ? SITE_WAYS : APP_WAYS;
  return list.filter(([f]) => flags.has(f))
    .map(([f, label]) => (f === "background" ? "its background processes" : f === "dns" ? "Can't load" : label)).join(" + ");
}

/** The flags that can't be ticked while `flag` is ticked (closing covers minimizing, greying and going back). */
const CLASH = {
  site: { close: ["back"], back: ["close"] },
  apps: { close: ["minimize", "grey"], minimize: ["close", "background", "grey"], grey: ["close", "background", "minimize"] },
};
const clashes = (group, flag) => (CLASH[group === "site" ? "site" : "apps"][flag] || []);

const section = (g, compact, lists) => `<section class="ways-g" data-g="${g}" hidden>` +
  (compact ? "" : `<div class="ways-h"><b class="cap">${esc(TITLES[g])}</b><span class="small muted">${esc(HINTS[g])}</span></div>`) +
  `<div class="way-list">${lists[g].map(([flag, label, help]) =>
    `<label class="check way${flag === "background" ? " way-sub" : ""}" data-w="${flag}"><input type="checkbox" data-flag="${flag}" data-way="${flag}"><span class="ellip">${esc(label)}</span>` +
    `<span class="way-help" tabindex="0" role="img" aria-label="${esc(label)}: ${esc(help)}" title="${esc(help)}">${ic("info")}</span></label>`).join("")}</div>` +
  (g === "file" && !compact ? `<p class="small muted ways-note">${esc(HOSTED_NOTE)}</p>` : "") + `</section>`;

/**
 * The one set of "When blocked" tick boxes (the Add / Edit tab, a group's Block method, a member's own way).
 *   createWays({onChange, groups, locked, compact}) -> {el, section(group), show(groups), values(group), value(group), set(group, flags), problem(group)}
 *   groups    which groups to draw at once (default: all four, hidden until show([...]) names the ones needed)
 *   locked    {group: [flags]} ways that already apply (the group's, for a site member's own way): shown ticked and greyed,
 *             and the ways they exclude can't be ticked; they are never part of values() / value()
 *   compact   no heading and no program-file note (the page around it says it)
 *   grey      offer "Grey it" for apps and categories (default yes; a mode that blocks an app closes it, so the Modes editor says no)
 *   section(g)  the <section> of one group, for a page that lays the groups out itself (its change events still reach onChange)
 *   values(g) the ticked flags, in list order      value(g) the same as "close,background", or null when none
 *   set(g, flags)  tick exactly these (an array or "close,background"; no onChange)
 * onChange({group}) runs when the owner ticks something.
 */
export function createWays({ onChange, groups, locked = {}, compact = false, grey = true } = {}) {
  const drawn = groups || GROUPS;
  const lists = grey ? LISTS : { ...LISTS, app: LISTS.app.filter((w) => w[0] !== "grey"), category: LISTS.category.filter((w) => w[0] !== "grey") };
  const root = el(`<div class="ways">${drawn.map((g) => section(g, compact, lists)).join("")}</div>`);
  const state = Object.fromEntries(drawn.map((g) => [g, defaultWays(g)]));
  const secs = Object.fromEntries(drawn.map((g) => [g, root.querySelector(`[data-g="${g}"]`)]));
  const fixed = (g) => locked[g] || [];
  const free = (g, flags) => flags.filter((f) => !fixed(g).includes(f) && !fixed(g).some((l) => clashes(g, l).includes(f)));
  const effective = (g) => [...new Set([...fixed(g), ...state[g]])];
  for (const g of drawn) state[g] = free(g, state[g]);
  const paint = (g) => {
    const all = effective(g);
    for (const label of secs[g].querySelectorAll("[data-w]")) {
      const flag = label.dataset.w, input = label.firstElementChild;
      input.checked = all.includes(flag);
      input.disabled = fixed(g).includes(flag) || !enabled(g, all, flag) || fixed(g).some((l) => clashes(g, l).includes(flag));
    }
  };
  drawn.forEach(paint);
  for (const g of drawn) {
    secs[g].addEventListener("change", (e) => {
      const input = e.target.closest("[data-flag]");
      if (!input) return;
      state[g] = free(g, toggleWay(g, effective(g), input.dataset.flag, input.checked));
      paint(g);
      if (onChange) onChange({ group: g });
    });
  }
  if (groups) for (const g of GROUPS) if (secs[g]) secs[g].hidden = false;
  const own = (g) => lists[g].map((w) => w[0]).filter((f) => state[g].includes(f));
  return {
    el: root,
    section: (g) => secs[g],
    show(shown) { for (const g of drawn) secs[g].hidden = !shown.includes(g); root.hidden = !shown.length; },
    values: (g) => own(g),
    value(g) {
      const flags = own(g);
      if (!flags.length) return null;
      if (g !== "site" && !effective(g).includes("close") && flags.every((f) => f === "background")) return null;
      return flags.join(",");
    },
    set(g, flags) {
      const wanted = Array.isArray(flags) ? flags : String(flags || "").split(",").filter(Boolean);
      const ordered = lists[g].map((w) => w[0]).filter((f) => wanted.includes(f));
      state[g] = free(g, ordered.reduce((acc, f) => toggleWay(g, acc, f, true), [...fixed(g)]));
      paint(g);
    },
    problem: (g) => waysProblem(g, effective(g)),
  };
}
