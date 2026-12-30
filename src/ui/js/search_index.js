// The entries of the Ctrl+K search (js/command_search.js): sidebar pages, tabs of Blocking, Screen Time and
// Notifications, cards and fields of the pages with settings, actions, and the items, groups and modes from Python
// (Api search_index). An entry is plain data: `run` is the Enter action for command_search.js, `tile` the kind class
// of an action's or mode's colored tile, `look` a group's icon and color.
// Reason: a page builds its cards on the first visit, and the search needs the entries before that.
// Exports: TABS, CARDS, THEMES, KIND_LABEL, pageEntries, cardEntries, actionEntries, dataEntries, rank.
import { NAV } from "./router.js";
import { fuzzyScore, plain } from "./wordlist.js";

export const KIND_LABEL = { action: "Action", page: "Page", setting: "Setting", mode: "Mode", group: "Group", item: "Item" };
const ORDER = Object.keys(KIND_LABEL);
export const MAX_RESULTS = 50;

const PAGE_WORDS = {
  dashboard: "home today", blocking: "blocks sites apps", antibypass: "challenge lock protect", screentime: "usage stats",
  netlog: "connections traffic network", modes: "focus work study pomodoro", reminders: "sleep bedtime breaks",
  notifications: "alerts warnings", requests: "supervisor", settings: "options preferences", about: "version updates",
};

/** The tabs a page opens with `{tab}` (the same ids and names as the pages' own TABS). */
export const TABS = {
  blocking: [["overview", "Overview"], ["groups", "Groups"], ["add", "Add"], ["protect", "Site protection"], ["calendar", "Calendar"]],
  screentime: [["overview", "Overview"], ["apps", "Apps"], ["websites", "Websites"], ["switches", "Switches"], ["calendar", "Calendar"]],
  notifications: [["settings", "Settings"], ["history", "History"]],
};
const TAB_WORDS = { add: "new block site app", protect: "safe search words lists", groups: "group", switches: "app switches", history: "past" };

/** The cards with settings, found by `card` (data-card) or `heading` (h3), or the whole page without both. `fields`
 *  are the row labels (matched by the closest label, small typos allowed). */
export const CARDS = [
  { page: "settings", card: "look", title: "Appearance", icon: "sparkle", fields: ["Theme", "Accent color", "Interface size", "Daily goal", "Reduce motion", "Download icons for my sites"] },
  { page: "settings", card: "reset", title: "Limit reset time", icon: "clock", fields: ["Reset at"], words: "limits start over day week month" },
  { page: "settings", card: "block-behavior", title: "Block behavior", icon: "ban", fields: ["Check minimized-site rules every"] },
  { page: "settings", card: "cats", title: "Categories", icon: "layers", words: "manage productive neutral distracting" },
  { page: "settings", card: "emergency", title: "Emergency unlock", icon: "lifebuoy", fields: ["Allow emergency unlocks"], words: "kinds uses" },
  { page: "settings", card: "backup", title: "Backup and export", icon: "download", fields: ["Settings backup", "Screen time"], words: "import restore csv" },
  { page: "settings", card: "applog", title: "App log", icon: "history", words: "events" },
  { page: "antibypass", card: "challenges", title: "Challenges", icon: "keyboard", words: "phrase lock",
    fields: ["Ask a challenge", "Protect the challenge", "Numbers & CAPITALS", "3x3 grid", "Use my own phrase", "Your own phrase", "Then wait", "Only during these hours", "Let me sort new apps without the challenge"] },
  { page: "antibypass", card: "pause", title: "Pause blocks", icon: "pause" },
  { page: "antibypass", card: "off", title: "Turn Lockdown off", icon: "power", words: "switch disable" },
  { page: "antibypass", heading: "Keeping Lockdown running", title: "Keeping Lockdown running", icon: "shield" },
  { page: "antibypass", heading: "Always on", title: "Always on", icon: "shield", fields: ["Uninstall protection", "Trusted time"], words: "clock" },
  { page: "notifications", tab: "settings", card: "alerts", title: "Blocked Visit Alerts", icon: "ban", fields: ["Show as", "Don't repeat for the same site within"] },
  { page: "notifications", tab: "settings", card: "warn", title: "Upcoming Blocks", icon: "timer",
    fields: ["Warn me", "While I'm using it, remind me again every", "Show warnings over full-screen apps and games", "Play a short sound", "Notify me when a block starts"] },
  { page: "notifications", tab: "settings", card: "front", title: "The app in front", icon: "bell", fields: ["Minutes before"], words: "warn games full-screen" },
  { page: "notifications", tab: "settings", card: "digest", title: "Weekly Summary", icon: "chart", words: "digest report" },
  { page: "reminders", card: "sleep", title: "Sleep", icon: "moon",
    fields: ["Remind me to go to bed", "Bedtime", "Heads-up", "Turn on a mode", "Dismiss wait", "Challenge before Dismiss", "Gray screen during bedtime", "Block clicks behind the bedtime screen"] },
  { page: "reminders", card: "break", title: "Breaks", icon: "coffee", fields: ["Remind me to take breaks", "Break length", "Snooze", "Strict break", "20-20-20"] },
  { page: "reminders", card: "own", title: "Your reminders", icon: "alarm" },
  { page: "blocking", tab: "protect", card: "lists", title: "Always-on lists", icon: "shield", words: "protection malware scam adult" },
  { page: "blocking", tab: "protect", card: "mine", title: "Your blocking lists", icon: "link" },
  { page: "blocking", tab: "protect", card: "safe", title: "Safe search", icon: "search", fields: ["Force SafeSearch", "YouTube Restricted Mode"] },
  { page: "blocking", tab: "protect", card: "words", title: "Blocked words", icon: "type", fields: ["Check the browser tab for blocked words", "Page with a blocked word"] },
  { page: "blocking", tab: "protect", card: "check", title: "Check a site", icon: "eye" },
  { page: "blocking", tab: "protect", card: "allowed", title: "Allowed anyway", icon: "unlock", words: "exceptions allow" },
  { page: "about", title: "Updates", icon: "download", fields: ["Updates", "Check automatically", "Tell me when a new version is found"], words: "version" },
];

export const THEMES = [["dark", "Dark", "moon"], ["light", "Light", "sun"], ["amoled", "AMOLED", "contrast"], ["system", "System", "contrast"]];

const titleOf = (id) => (NAV.find((n) => n && n.id === id) || { title: id }).title;
const entry = (kind, key, title, more) => ({ kind, key: `${kind}:${key}`, title, sub: "", icon: "", tile: "", words: "", keys: "", ...more });

/** Every sidebar page (Ctrl+1 to Ctrl+9 open the first 9) and every tab of a page with tabs. */
export function pageEntries() {
  const out = [];
  NAV.filter(Boolean).forEach((n, i) => {
    out.push(entry("page", n.id, n.title, { sub: "Page", icon: n.icon, words: PAGE_WORDS[n.id] || "", keys: i < 9 ? `Control+${i + 1}` : "", run: { go: [n.id] } }));
    for (const [tab, label] of TABS[n.id] || []) {
      out.push(entry("page", `${n.id}/${tab}`, label, { sub: `${n.title} tab`, icon: n.icon, words: TAB_WORDS[tab] || "", run: { go: [n.id, { tab }] } }));
    }
  });
  return out;
}

/** A card, and each of its rows as its own entry. A card found by neither key nor heading jumps to its first row. */
export function cardEntries() {
  const out = [];
  CARDS.forEach((c, i) => {
    const tab = c.tab && (TABS[c.page] || []).find((t) => t[0] === c.tab);
    const where = tab ? `${titleOf(c.page)} · ${tab[1]}` : titleOf(c.page);
    const key = `${c.page}/${c.card || c.heading || i}`;
    const jump = { page: c.page, tab: c.tab, card: c.card, heading: c.heading };
    if (!c.card && !c.heading && c.fields) jump.field = c.fields[0];
    out.push(entry("setting", key, c.title, { sub: where, icon: c.icon, words: `${(c.fields || []).join(" ")} ${c.words || ""}`, run: { jump } }));
    for (const field of c.fields || []) {
      if (field !== c.title) out.push(entry("setting", `${key}/${field}`, field, { sub: `${where} · ${c.title}`, icon: c.icon, words: c.words || "", run: { jump: { ...jump, field } } }));
    }
  });
  return out;
}

/** The actions, as the status `st` (ld.status) allows them right now. Each runs what its button on a page runs. */
export function actionEntries(st = {}) {
  const out = [];
  const add = (key, title, icon, tile, run, words = "", keys = "") => out.push(entry("action", key, title, { icon, tile, run, words, keys }));
  add("add", "Add a block", "plus", "k-brand", { go: ["blocking", { tab: "add" }] }, "new site app website program", "Control+N");
  if (st.off) add("on", "Turn Lockdown back on", "power", "k-ok", { call: "antibypass_switch_on" }, "switch enable");
  else if (st.pause) add("resume", "Resume blocks", "play", "k-ok", { call: "pause_resume" }, "unpause continue");
  else add("pause", "Pause blocks", "pause", "k-temp", { go: ["antibypass", { focus: "pause" }] }, "break suspend");
  if (st.mode && st.mode.name) add("stop-mode", `Stop ${st.mode.name}`, "target", "k-mode", { stopMode: true }, "mode end");
  const ab = st.antibypass || {};
  if (ab.status === "phrase") add("unlock", "Unlock to edit", "unlock", "k-protect", { unlock: true }, "anti-bypass challenge");
  else if (ab.unlocked_until) add("lock", "Lock now", "lock", "k-protect", { call: "antibypass_lock" }, "anti-bypass challenge");
  add("emergency", "Emergency unlock", "lifebuoy", "k-emerg", { emergency: true }, "unblock");
  add("shortcuts", "Keyboard shortcuts", "keyboard", "k-grey", { shortcuts: true }, "keys hotkeys help", "?");
  for (const [value, name, icon] of THEMES) add(`theme-${value}`, `${name} theme`, icon, "k-grey", { theme: value }, "appearance look");
  return out;
}

/** The items, groups and modes of a search_index answer. */
export function dataEntries(index = {}) {
  const out = [];
  for (const i of index.items || []) {
    const cat = !!i.icon && i.icon.k === "category";             // (a whole category: its tile, there is no app or site icon)
    out.push(entry("item", i.id, i.name, { sub: i.disabled ? `${i.sub} · Disabled` : i.sub, app: cat ? null : i.icon,
      icon: cat ? "layers" : "", tile: cat ? "k-brand" : "", run: { item: i.id } }));
  }
  for (const g of index.groups || []) {
    out.push(entry("group", g.id, g.name, { sub: `${g.count} member${g.count === 1 ? "" : "s"}${g.disabled ? " · Disabled" : ""}`, icon: "layers",
      look: g.look || null, run: { group: g.id } }));
  }
  for (const m of index.modes || []) out.push(entry("mode", m.id, m.name, { icon: "target", tile: "k-mode", run: { mode: m.id } }));
  return out;
}

/** The entries that match `query`, best first, at most `max`: every typed word found, small typos fine (search.py's
 *  rules), a match in the title before one in the other words, then a title that starts with the query, then by kind
 *  (actions, pages, settings, modes, groups, items). No query: the actions and the sidebar pages. */
export function rank(entries, query, max = MAX_RESULTS) {
  const q = String(query || "").trim();
  if (!q) return entries.filter((e) => e.kind === "action" || (e.kind === "page" && !e.key.includes("/"))).slice(0, max);
  const pq = plain(q), found = [];
  for (const e of entries) {
    let late = 0, score = fuzzyScore(q, e.title);
    if (score === null) {
      score = fuzzyScore(q, `${e.title} ${e.sub} ${e.words}`);
      if (score === null) continue;
      late = 1;
    }
    found.push([late, score, plain(e.title).startsWith(pq) ? 0 : 1, ORDER.indexOf(e.kind), e.title.length, e]);
  }
  found.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3] || a[4] - b[4] || a[5].title.localeCompare(b[5].title));
  return found.slice(0, max).map((f) => f[5]);
}
